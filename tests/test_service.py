import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
from cryptography import x509

from swarm import __main__ as app


def test_phone_chain(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "HOME", tmp_path)
    host = "192.168.1.80"
    args = app.certificate(host)
    ca = (tmp_path / (host + "-root.cer")).read_bytes()
    root = x509.load_der_x509_certificate(ca)
    leaf = x509.load_pem_x509_certificate(Path(args["ssl_certfile"]).read_bytes())
    leaf.verify_directly_issued_by(root)
    assert (
        str(leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value[0].value) == host
    )
    assert len(list(tmp_path.glob("*.key"))) == 1
    assert app.certificate(host) == args
    assert (tmp_path / (host + "-root.cer")).read_bytes() == ca


def test_singleton_stop_and_key(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = dict(
        os.environ, SWARMDESK_HOME=str(tmp_path), SWARMDESK_INITIAL_KEY=secrets.token_urlsafe(32)
    )
    argv = [sys.executable, "-m", "swarm", "--port", str(port), "--no-open"]
    proc = subprocess.Popen(argv, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(120):
            if (tmp_path / "running.json").exists():
                break
            assert proc.poll() is None
            time.sleep(0.1)
        assert "Already running" in subprocess.check_output(argv, env=env, text=True)
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as c:
            assert c.get("/api/state").status_code == 401
            result = subprocess.check_output(argv + ["--new-key"], env=env, text=True)
            key = result.strip().split()[-1]
            assert c.post("/api/login", json={"key": key}).status_code == 200
            assert len(c.get("/api/state").json()["keys"]) == 2
        subprocess.check_call(argv + ["--stop"], env=env)
        assert proc.wait(12) == 0 and not (tmp_path / "running.json").exists()
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(10)
