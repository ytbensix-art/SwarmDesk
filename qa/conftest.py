"""Black-box fixtures. Start only an isolated child service, never an installed instance."""
from __future__ import annotations

import contextlib
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import sys
import time

import httpx
import psutil
import pytest


QA = Path(__file__).resolve().parent
ROOT = QA.parent
sys.path.insert(0, str(ROOT))
if (QA / ".deps").is_dir():
    sys.path.insert(0, str(QA / ".deps"))
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(QA / ".deps/pw-browsers"))


def eventually(check, seconds=10, step=.15):
    deadline = time.monotonic() + seconds
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() >= deadline:
            pytest.fail(f"Timed out after {seconds}s waiting on {check.__name__}")
        time.sleep(step)


class Client:
    def __init__(self, url, verify=True):
        self.http = httpx.Client(base_url=url, timeout=30, trust_env=False, verify=verify)
        self.id = None

    def login(self, key, name="QA"):
        response = self.http.post("/api/login", json={"key": key, "name": name})
        assert response.status_code == 200, f"Login returned {response.status_code}"
        self.id = response.json()["id"]
        return response

    def state(self):
        response = self.http.get("/api/state")
        assert response.status_code == 200, f"state returned {response.status_code}"
        return response.json()

    def post(self, op, **body):
        return self.http.post("/api/action", json={"op": op, **body})

    def act(self, op, **body):
        response = self.post(op, **body)
        assert response.is_success, f"{op} returned {response.status_code} {response.text[:160]}"
        return response.json()

    def get(self, collection, record_id):
        return next(i for i in self.state()[collection] if i["id"] == record_id)

    def chat(self, project_id, **options):
        return self.act("chat.create", **{
            "project_id": project_id, "title": "Проверка", "mode": "chat",
            "model": "", "reasoning": "default", "access": "restricted", **options,
        })["id"]

    def wait_command(self, terminal_id, seconds=15):
        def exited():
            result = self.act("terminal.read", id=terminal_id)
            if result.get("code") is not None:
                return result
        return eventually(exited, seconds=seconds)

    def close(self):
        self.http.close()


class Sandbox:
    def __init__(self, root):
        self.root = root
        self.home = root / "home"
        self.key = secrets.token_urlsafe(32)
        self.process = None

    def start(self, module="swarm", tls=None):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        scheme = "https" if tls else "http"
        self.url = f"{scheme}://127.0.0.1:{port}"
        self.verify = True
        extra = []
        if tls:
            extra = ["--cert", tls["ssl_certfile"], "--keyfile", tls["ssl_keyfile"]]
            self.verify = ssl.create_default_context(cafile=tls["ssl_certfile"])
        env = {k: v for k, v in os.environ.items() if not k.startswith("SWARMDESK_")}
        env.update(SWARMDESK_HOME=str(self.home), SWARMDESK_INITIAL_KEY=self.key,
                   PYTHONUTF8="1", PYTHONUNBUFFERED="1", NO_PROXY="localhost,127.0.0.1")
        self.log = self.root / "server.log"
        with self.log.open("a", encoding="utf-8") as log:
            self.process = subprocess.Popen(
                [sys.executable, "-m", module, "--port", str(port), "--no-open", *extra],
                env=env, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        with httpx.Client(base_url=self.url, trust_env=False, timeout=1, verify=self.verify) as probe:
            def ready():
                if self.process.poll() is not None:
                    detail = self.log.read_text(encoding="utf-8", errors="replace")
                    raise RuntimeError(detail[-1000:].replace(self.key, "[redacted]"))
                with contextlib.suppress(httpx.HTTPError):
                    return probe.get("/api/health").status_code == 200
            eventually(ready, seconds=30)

    def stop(self):
        proc = self.process
        if proc and proc.poll() is None:
            with contextlib.suppress(psutil.NoSuchProcess):
                children = psutil.Process(proc.pid).children(recursive=True)
                proc.terminate()
                for child in children:
                    with contextlib.suppress(psutil.NoSuchProcess):
                        child.terminate()
                _, alive = psutil.wait_procs(children, timeout=5)
                for child in alive:
                    with contextlib.suppress(psutil.NoSuchProcess):
                        child.kill()
            proc.wait(timeout=10)

    @contextlib.contextmanager
    def client(self, name="QA", key=None, login=True):
        client = Client(self.url, self.verify)
        try:
            if login:
                client.login(key or self.key, name)
            yield client
        finally:
            client.close()


@pytest.fixture(scope="session")
def service(tmp_path_factory):
    sandbox = Sandbox(tmp_path_factory.mktemp("service"))
    try:
        sandbox.start()
        yield sandbox
    finally:
        sandbox.stop()


@pytest.fixture
def client(service):
    with service.client() as active:
        yield active


@pytest.fixture
def project(tmp_path, client):
    path = tmp_path / "Тестовый проект"
    path.mkdir()
    project_id = client.act("project.add", path=str(path), name="Проверка")["id"]
    return project_id, path


@pytest.fixture
def settings(client):
    before = client.state()["settings"]
    try:
        yield before
    finally:
        client.act("settings", **before)
