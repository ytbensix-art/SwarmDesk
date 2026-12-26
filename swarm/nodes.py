"""Loopback-only llama.cpp worker control and machine telemetry."""
import asyncio
import contextlib
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
import uuid

import psutil

HOME = Path(__file__).resolve().parents[1]
RUNTIME = HOME / ".runtime" / "llama"
SUFFIX = ".exe" if os.name == "nt" else ""
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BUILD = "b13171"
MIB = 1 << 20
RESERVE = 4096


def child_env():
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("LLAMA_", "GGML_", "HF_", "OPENCODE_", "SWARMDESK_"))}
    if os.name != "nt":
        env["LD_LIBRARY_PATH"] = os.pathsep.join([str(RUNTIME), env.get("LD_LIBRARY_PATH", "")]).rstrip(":")
    return env


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def hardware(with_gpu=True):
    mem = psutil.virtual_memory()
    info = dict(cpu=platform.processor() or platform.machine(),
                cpu_percent=psutil.cpu_percent(), threads=psutil.cpu_count(),
                cores=psutil.cpu_count(logical=False) or 1, ram_total_mib=mem.total // MIB,
                ram_free_mib=mem.available // MIB, gpus=[])
    if os.name == "nt":
        import winreg
        with contextlib.suppress(OSError):
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                info["cpu"] = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    if with_gpu and shutil.which("nvidia-smi"):
        try:
            result = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,memory.free,utilization.gpu",
                                     "--format=csv,noheader,nounits"], timeout=4, capture_output=True,
                                    text=True, creationflags=HIDDEN, check=True)
            for line in result.stdout.splitlines():
                name, total, free, utilization = line.rsplit(",", 3)
                info["gpus"].append(dict(name=name.strip(), total_mib=int(total), free_mib=int(free),
                                         util_percent=int(utilization) if utilization.strip().isdigit() else None))
        except (ValueError, OSError, subprocess.SubprocessError):
            pass
    return info


def new_id():
    return uuid.uuid4().hex[:12]


def write_json(path, result):
    tmp = path.with_suffix(".new")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def read_json(path, default):
    return json.loads(path.read_text(encoding="utf8")) if path.exists() else default


async def terminate(proc):
    if proc.poll() is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        proc.terminate()
        try:
            await asyncio.to_thread(proc.wait, timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            await asyncio.to_thread(proc.wait)


BENCH = 2 * MIB
SERVICE = "_swarmdesk._tcp.local."
SSH = ("ssh",)
NETWORKS = tuple(ipaddress.IPv4Network(s) for s in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def worker(port, device, threads):
    """Run under an SSH exec channel or a local parent. EOF owns worker lifetime."""
    if not 1024 <= port < 65536 or not 1 <= threads <= 1024 or not re.fullmatch("CPU|CUDA[0-9]", device):
        raise ValueError("Invalid RPC settings")
    rpc = RUNTIME / ("ggml-rpc-server" + SUFFIX)
    manifest = read_json(RUNTIME / "release.json", {})
    if manifest.get("build") != BUILD:
        raise RuntimeError(f"Run scripts/install_llama.py first ({BUILD})")
    logdir = HOME / ".runtime" / "node-logs"
    logdir.mkdir(parents=True, exist_ok=True)
    logpath = logdir / f"rpc-{port}.log"
    with logpath.open("wb") as log:
        process = subprocess.Popen([str(rpc), "--host", "127.0.0.1", "--port", str(port),
                                    "--device", device, "--threads", str(threads)], env=child_env(),
                                   cwd=RUNTIME, creationflags=HIDDEN, stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=subprocess.STDOUT)
    out = sys.stdout.buffer

    def info():
        stats = hardware()
        stats["worker_rss_mib"] = round(psutil.Process(process.pid).memory_info().rss / MIB, 2)
        out.write(json.dumps(dict(build=BUILD, pid=process.pid, hardware=stats)).encode() + b"\n")
        out.flush()

    try:
        for _ in range(450):
            if process.poll() is not None:
                raise RuntimeError(logpath.read_bytes()[-500:].decode("utf8", "replace"))
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=.1):
                    break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError("RPC startup timed out")
        info()
        # Only three one-byte commands are accepted. No remote script/file interface.
        payload = None
        while process.poll() is None:
            cmd = sys.stdin.buffer.read(1)
            if cmd == b"s":
                info()
            elif cmd == b"p":
                out.write(b"p")
                out.flush()
            elif cmd == b"b":
                if payload is None:
                    payload = os.urandom(BENCH)
                out.write(payload)
                out.flush()
            else:
                break
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=5)


def lan_ip(host):
    try:
        ip = ipaddress.IPv4Address(host)
        return any(ip in net for net in NETWORKS)
    except ipaddress.AddressValueError:
        return False


def discover(*, interfaces=None):
    from zeroconf import ServiceBrowser, ServiceListener, Zeroconf, IPVersion
    rows = {}

    class Listener(ServiceListener):
        def add_service(self, zc, type_, name):
            entry = zc.get_service_info(type_, name, timeout=700)
            if entry:
                for address in entry.parsed_addresses(IPVersion.V4Only):
                    if lan_ip(address):
                        rows[address] = dict(host=address, name=name.split(".", 1)[0], port=entry.port)

        update_service = add_service

        def remove_service(self, zc, type_, name):
            return

    with Zeroconf(ip_version=IPVersion.V4Only, **({"interfaces": interfaces} if interfaces else {})) as zc:
        browser = ServiceBrowser(zc, SERVICE, Listener())
        time.sleep(2)
        browser.cancel()
    return list(rows.values())


def validate_node(data):
    node = dict(id=data.get("id") or new_id(), host=data.get("host", "127.0.0.1"),
                port=data.get("port", 22), user=data.get("user", ""), device=data.get("device", "CPU"),
                threads=data.get("threads", max(1, (psutil.cpu_count(logical=False) or 1) // 2)),
                python=data.get("python", "python"))
    if not re.fullmatch(r"[\w-]{1,64}", str(node["id"])) or not isinstance(node["id"], str):
        raise ValueError("Некорректный идентификатор")
    if not isinstance(node["host"], str):
        raise ValueError("Укажите IPv4-адрес строкой")
    if node["host"] != "127.0.0.1":
        if not lan_ip(node["host"]):
            raise ValueError("Допустимы только частные IPv4-адреса LAN или 127.0.0.1")
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}", node["user"]):
            raise ValueError("Укажите имя пользователя SSH")
    if node["python"] not in ("python", "python3") or not re.fullmatch("CPU|CUDA[0-9]", node["device"]):
        raise ValueError("Ожидается CPU или CUDA0 … CUDA9")
    if not 1 <= int(node["port"]) <= 65535 or not 1 <= int(node["threads"]) <= 1024:
        raise ValueError("Некорректный порт или число потоков")
    node.update(port=int(node["port"]), threads=int(node["threads"]))
    return node


class Link:
    def __init__(self, node, folder):
        self.node = node
        self.process = None
        self.local = node["host"] == "127.0.0.1"
        self.port = free_port()
        self.log = folder / "logs" / f"node-{node['id']}.log"
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.lock = asyncio.Lock()

    def launch(self, *, model=False):
        n = self.node
        rpc_port = self.port if self.local else 51000 + int.from_bytes(os.urandom(2)) % 13000
        args = ["--model", str(rpc_port)] if model else ["--serve", str(rpc_port), n["device"], str(n["threads"])]
        if model:
            self.log = self.log.with_name(f"model-{n['id']}-{self.port}.log")
        if self.local:
            cmd = [sys.executable, str(Path(__file__).resolve()), *args]
        else:
            cmd = [*SSH, "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes", "-oForwardX11=no",
                   "-oExitOnForwardFailure=yes", "-oForwardAgent=no", "-oConnectTimeout=8",
                   "-oServerAliveInterval=5", "-oServerAliveCountMax=2",
                   "-L", f"127.0.0.1:{self.port}:127.0.0.1:{rpc_port}",
                   "-p", str(n["port"]), "-l", n["user"], n["host"],
                   n["python"], ".swarmdesk-node/serve.py", *args]
        env = child_env() if self.local else os.environ.copy()
        with self.log.open("wb") as log:
            self.process = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=log, creationflags=HIDDEN)

    def request(self, command, count=0):
        proc = self.process
        if command:
            proc.stdin.write(command)
            proc.stdin.flush()
        data = proc.stdout.read(count) if count else proc.stdout.readline(32768)
        if not data or (count and len(data) != count):
            raise RuntimeError("Потеряно соединение с узлом")
        return data

    def sample(self, first):
        data = json.loads(self.request(b"" if first else b"s"))
        if data.get("build") != BUILD:
            raise RuntimeError(f"Нужно обновить узел до {BUILD}")
        start = time.perf_counter()
        if self.request(b"p", 1) != b"p":
            raise RuntimeError("Ошибка связи с узлом")
        data["latency_ms"] = round((time.perf_counter() - start) * 1000, 3)
        if first:
            start = time.perf_counter()
            self.request(b"b", BENCH)
            data["mbps"] = round(8 * BENCH / 1e6 / (time.perf_counter() - start), 2)
            data["transport"] = "pipe" if self.local else "ssh"
            with socket.create_connection(("127.0.0.1", self.port), timeout=2):
                pass
        return data

    async def close(self):
        proc = self.process
        if proc is None:
            return
        with contextlib.suppress(OSError):
            proc.stdin.close()
        try:
            await asyncio.to_thread(proc.wait, timeout=4)
        except subprocess.TimeoutExpired:
            await terminate(proc)
        proc.stdout.close()


def offline(node, error=""):
    return dict(**node, state="offline", error=error, latency_ms=None, mbps=None, hardware={}, rpc_port=None)


class Nodes:
    def __init__(self, folder, router):
        self.file = folder / "nodes.json"
        self.config = {n["id"]: validate_node(n) for n in read_json(self.file, [])}
        self.rows = {key: offline(n) for key, n in self.config.items()}
        self.folder = folder
        self.links = {}
        self.locks = {}
        self._routes(router)

    @staticmethod
    def capacity(row):
        hw = row["hardware"]
        if row["device"] == "CPU":
            size = hw["ram_free_mib"] - RESERVE
        else:
            index = int(row["device"][4:])
            size = hw["gpus"][index]["free_mib"] - 768 if index < len(hw["gpus"]) else 0
        if size < 100:
            raise ValueError(f"Узел {row['id']} не имеет достаточной свободной памяти")
        return size

    async def add(self, data):
        node = validate_node(data)
        key = node["id"]
        if key in self.config:
            raise ValueError("Узел с таким id уже существует")
        self.config[key] = node
        self.rows[key] = offline(node)
        write_json(self.file, list(self.config.values()))
        return await self.connect(key)

    def _lock(self, key):
        return self.locks.setdefault(key, asyncio.Lock())

    async def _drop(self, key, error=""):
        link = self.links.pop(key, None)
        self.rows[key] = offline(self.config[key], error)
        if link:
            await link.close()

    async def _poll(self, key, first=False):
        conn = self.links[key]
        try:
            if first:
                conn.launch()
            stats = await asyncio.wait_for(asyncio.to_thread(conn.sample, first), timeout=60 if first else 9)
            if stats["hardware"]["ram_free_mib"] < RESERVE:
                raise RuntimeError("Узел отключён, свободно меньше 4 ГиБ RAM")
            self.rows[key].update(stats, state="online", rpc_port=conn.port, last_seen=int(time.time()))
        except asyncio.CancelledError:
            await self._drop(key)
            raise
        except Exception as exc:
            detail = str(exc) or "Тайм-аут подключения к узлу"
            if conn.log.exists():
                detail += " " + conn.log.read_bytes()[-450:].decode("utf8", "replace").strip()
            await self._drop(key, detail.strip())

    async def connect(self, key):
        async with self._lock(key):
            if key not in self.config:
                raise ValueError("Узел не найден")
            if key not in self.links:
                self.rows[key].update(state="connecting", error="")
                self.links[key] = Link(self.config[key], self.folder)
                await self._poll(key, True)
            return self.rows[key]

    async def disconnect(self, key, delete=False):
        async with self._lock(key):
            if key not in self.config:
                raise ValueError("Узел не найден")
            await self._drop(key)
            if delete:
                del self.config[key], self.rows[key]
                write_json(self.file, list(self.config.values()))
            return {"disconnected": True}

    async def refresh(self):
        async def update(key):
            if self._lock(key).locked():
                return
            async with self._lock(key):
                if key in self.links:
                    await self._poll(key)
        await asyncio.gather(*(update(key) for key in list(self.links)))

    async def close(self):
        await asyncio.gather(*(self.disconnect(key) for key in list(self.links)))

    def _routes(self, router):
        from fastapi import HTTPException, Request

        @router.get("/nodes/discover")
        async def discover_nodes():
            return await asyncio.to_thread(discover)

        @router.post("/nodes")
        async def create_node(data: dict):
            try:
                return await self.add(data)
            except (ValueError, TypeError) as exc:
                raise HTTPException(400, str(exc)) from exc

        @router.post("/nodes/{node_id}/connect")
        async def connect_node(node_id: str):
            if node_id not in self.config:
                raise HTTPException(404, "Узел не найден")
            return await self.connect(node_id)

        @router.post("/nodes/{node_id}/disconnect")
        @router.delete("/nodes/{node_id}")
        async def disconnect_node(node_id: str, request: Request):
            if node_id not in self.config:
                raise HTTPException(404, "Узел не найден")
            return await self.disconnect(node_id, delete=request.method == "DELETE")


if __name__ == "__main__":
    try:
        if len(sys.argv) == 5 and sys.argv[1] == "--serve":
            worker(int(sys.argv[2]), sys.argv[3], int(sys.argv[4]))
        elif len(sys.argv) == 3 and sys.argv[1] == "--model":
            sys.path.insert(0, str(HOME))
            from swarm.inference import model_worker
            asyncio.run(model_worker(int(sys.argv[2])))
        else:
            raise ValueError("Unknown worker mode")
    except Exception as exc:
        sys.stderr.buffer.write((str(exc) + "\n").encode())
        sys.exit(1)
