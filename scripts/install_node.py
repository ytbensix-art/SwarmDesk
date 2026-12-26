"""Prepare the SSH worker for a single, unprivileged user. Does not change sshd."""
import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import venv

from install_llama import install, install_experimental

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "swarm" / "nodes.py"
ENV = ROOT / ".runtime" / "node-venv"
PY = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PACKAGES = ["psutil==7.2.2", "httpx==0.29.0", "pydantic==2.14.4", "fastapi==0.168.5", "zeroconf==0.154.1"]


def announce(port):
    from zeroconf import ServiceInfo, Zeroconf, IPVersion
    sys.path.insert(0, str(ROOT))
    import psutil
    from swarm.nodes import SERVICE, lan_ip
    host = socket.gethostname().split(".")[0]
    addresses = [socket.inet_aton(a.address) for records in psutil.net_if_addrs().values()
                 for a in records if a.family == socket.AF_INET and lan_ip(a.address)]
    if not addresses:
        raise SystemExit("No private IPv4 address")
    info = ServiceInfo(SERVICE, f"{host}.{SERVICE}", addresses=addresses, port=port, server=host + ".local.")
    with Zeroconf(ip_version=IPVersion.V4Only) as zc:
        zc.register_service(info)
        print("Advertising SSH port", port, "until Ctrl+C")
        try:
            while True:
                time.sleep(30)
        except KeyboardInterrupt:
            zc.unregister_service(info)


def bootstrap(home, python=PY):
    folder = home / ".swarmdesk-node"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    launch = folder / "serve.py"
    tag = "# SwarmDesk SSH worker\n"
    if launch.exists() and not launch.read_text(encoding="utf8").startswith(tag):
        raise RuntimeError(f"Unmanaged launcher at {launch}")
    script = tag + "import subprocess,sys\n" + (
        f"sys.exit(subprocess.call([{str(python)!r}, {str(WORKER)!r}, *sys.argv[1:]]))\n")
    launch.write_text(script, encoding="utf8")
    print("Worker launcher", launch)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", choices=["auto", "cuda", "cpu"], default="auto")
    parser.add_argument("--experimental", action="store_true")
    parser.add_argument("--advertise", action="store_true", help="Announce host name and SSH port via mDNS until stopped")
    parser.add_argument("--port", type=int, default=22)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--announce-only", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.announce_only:
        announce(args.port)
        raise SystemExit
    if sys.version_info < (3, 13):
        raise SystemExit("Use Python 3.13 or newer")
    install(args.backend, args.cache)
    if args.experimental:
        install_experimental(args.cache)
    if not PY.exists():
        venv.EnvBuilder(with_pip=True).create(ENV)
    subprocess.check_call([PY, "-m", "pip", "install", *PACKAGES])
    bootstrap(Path.home())
    print("Ready. Ensure SSH key access and a verified host key on the coordinator.")
    if args.advertise:
        subprocess.check_call([PY, __file__, "--announce-only", "--port", str(args.port)])
