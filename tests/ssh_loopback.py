"""Optional OpenSSH + llama.cpp integration check. No system SSH server required."""
import asyncio
import getpass
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import asyncssh

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from install_node import bootstrap
from swarm import nodes
from swarm.inference import DEFAULT, SERVER, Inference


async def relay(reader, writer):
    while chunk := await reader.read(65536):
        writer.write(chunk)
        await writer.drain()


async def run_worker(remote, home, allowed_ports):
    # Never shell out to a command supplied by a client. Only our two launcher
    # invocations are permitted, with CPU devices and ephemeral loopback ports.
    match = re.fullmatch(
        r"python \.swarmdesk-node/serve\.py (--serve|--model) (\d{5})(?: CPU (\d{1,4}))?",
        remote.command or "",
    )
    if not match or (match[1] == "--serve") != bool(match[3]):
        remote.exit(1)
        return
    port = int(match[2])
    if not 51000 <= port < 64000:
        remote.exit(1)
        return
    args = [match[1], str(port)]
    if match[3]:
        args += ["CPU", match[3]]
    proc = await asyncio.create_subprocess_exec(
        sys.executable, str(home / ".swarmdesk-node" / "serve.py"), *args,
        cwd=home, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, creationflags=nodes.HIDDEN,
    )
    allowed_ports.add(port)

    async def inbound():
        try:
            await relay(remote.stdin, proc.stdin)
        finally:
            proc.stdin.close()

    sender = asyncio.create_task(inbound())
    try:
        await asyncio.gather(relay(proc.stdout, remote.stdout), relay(proc.stderr, remote.stderr))
        remote.exit(await proc.wait())
    finally:
        allowed_ports.discard(port)
        sender.cancel()
        await asyncio.gather(sender, return_exceptions=True)
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 8)
        except TimeoutError:
            proc.kill()
            await proc.wait()


async def check_rpc(port):
    endpoint = f"127.0.0.1:{port}"
    proc = await asyncio.create_subprocess_exec(
        str(SERVER), "--rpc", endpoint, "--list-devices", env=nodes.child_env(),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, creationflags=nodes.HIDDEN,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 60)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode or not any(b"RPC0" in line and endpoint.encode() in line for line in out.splitlines()):
        raise RuntimeError("The forwarded RPC worker was not listed by llama.cpp")
    print("RPC0 discovered through SSH")


async def check_model(home, port):
    inf = Inference(home / "controller")
    try:
        await inf.start()
        node = await inf.nodes.add(dict(id="worker", host="127.0.0.1", user="worker", port=port, device="CPU"))
        if node["state"] != "online" or node.get("transport") != "ssh":
            raise RuntimeError("SSH worker unavailable: " + node["error"])
        await check_rpc(node["rpc_port"])
        await inf.save_profile(dict(id="remote", name="remote", path=str(DEFAULT.resolve()),
                                    remote_node="worker", gpu_layers=0, ctx=2048, parallel=1, threads=3))
        async with inf.lease("remote") as lm:
            result = await lm.chat([dict(role="user", content="What is 5+7? Answer only with one number.")],
                                   max_tokens=10, temperature=0)
            if result["choices"][0]["message"]["content"].strip() != "12":
                raise AssertionError("Expected the remote CPU model to answer 12")
        await inf.stop("remote")
        print("Independent llama-server returned 12 through SSH")
    finally:
        await inf.close()


async def main(home):
    if not shutil.which("ssh") or not SERVER.is_file() or not DEFAULT.is_file():
        raise SystemExit("Requires OpenSSH, installed llama.cpp and a local GGUF (SWARMDESK_MODEL)")
    bootstrap(home, Path(sys.executable))
    client = asyncssh.generate_private_key("ssh-ed25519")
    host = asyncssh.generate_private_key("ssh-ed25519")
    identity, known = home / "client", home / "known_hosts"
    client.write_private_key(identity)
    if os.name == "nt":
        subprocess.run(["icacls.exe", str(identity), "/inheritance:r", "/grant:r", getpass.getuser() + ":F"],
                       check=True, capture_output=True, creationflags=nodes.HIDDEN)
    else:
        identity.chmod(0o600)
    ports = set()

    class LoopbackServer(asyncssh.SSHServer):
        def begin_auth(self, username):
            return True

        def public_key_auth_supported(self):
            return True

        def validate_public_key(self, username, key):
            return username == "worker" and key == client.convert_to_public()

        def connection_requested(self, dest_host, dest_port, *_):
            return dest_host == "127.0.0.1" and dest_port in ports

    async def worker(remote):
        await run_worker(remote, home, ports)

    sshd = await asyncssh.create_server(LoopbackServer, "127.0.0.1", 0, server_host_keys=[host],
                                        process_factory=worker, encoding=None)
    try:
        port = sshd.get_port()
        known.write_bytes(f"[127.0.0.1]:{port} ".encode() + host.export_public_key())
        ssh = ("ssh", "-F", "none", "-oIdentitiesOnly=yes", "-oIdentityAgent=none",
               "-oGlobalKnownHostsFile=none", '-oUserKnownHostsFile="' + known.as_posix() + '"',
               "-i", str(identity))
        # Production shortcuts loopback to local pipes. Exercise the real SSH branch
        # in this process while keeping both sides exclusively on 127.0.0.1.
        original = nodes.Link.__init__

        def force_ssh(link, *args, **kwargs):
            original(link, *args, **kwargs)
            link.local = False

        with patch.object(nodes, "SSH", ssh), patch.object(nodes.Link, "__init__", force_ssh):
            await asyncio.wait_for(check_model(home, port), timeout=480)
    finally:
        sshd.close()
        await sshd.wait_closed()


if __name__ == "__main__":
    with TemporaryDirectory(prefix="swarmdesk-ssh-") as tmp, patch.dict(os.environ, {"CUDA_VISIBLE_DEVICES": "-1"}):
        asyncio.run(main(Path(tmp)))
    print("PASS")
