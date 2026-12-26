"""Run the authenticated local web service."""

import argparse
import asyncio
import contextlib
import datetime
import ipaddress
import json
import os
import secrets
import sys
import webbrowser
from collections import defaultdict, deque

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .service import Service
from .storage import HOME, ROOT, Store, digest, now


def create_app(db, host, port, secure):
    service = Service(db)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        await service.start()
        try:
            yield
        finally:
            await service.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.include_router(service.inf.router, prefix="/api")
    cookie = f"sd_{port}"
    app.state.ticket = None
    app.state.stopping = False
    attempts = defaultdict(deque)

    def session(req):
        token = digest(req.cookies.get(cookie, ""))
        for d in db.where("devices"):
            if (
                secrets.compare_digest(token, d["_hash"])
                and d["key_id"] in db.data["keys"]
                and now() - d["last"] < 2592000
            ):
                if now() - d["last"] > 45:
                    db.put("devices", d, last=now())
                return d

    @app.middleware("http")
    async def guard(req, call_next):
        def deny(status, message):
            return JSONResponse({"detail": message}, status_code=status)

        expected = req.headers.get("host", "")
        if expected not in {f"{h}:{port}" for h in (host, "localhost", "127.0.0.1")}:
            return deny(403, "Invalid host")
        origin = req.headers.get("origin")
        if origin and origin != f"{req.url.scheme}://{expected}":
            return deny(403, "Invalid origin")
        if (
            req.method not in ("GET", "HEAD", "DELETE")
            and req.headers.get("content-type", "").split(";")[0] != "application/json"
        ):
            if req.headers.get("content-length", "0") != "0":
                return deny(415, "JSON required")
        if req.url.path.startswith("/api") and req.url.path not in ("/api/login", "/api/health"):
            req.state.device = session(req)
            if not req.state.device:
                return deny(401, "Sign in")
        response = await call_next(req)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:",
            }
        )
        return response

    async def invalid(req, e):
        return JSONResponse({"detail": str(e)}, status_code=400)

    for exc in (ValueError, KeyError, OSError, TypeError, RuntimeError):
        app.add_exception_handler(exc, invalid)

    @app.get("/api/health")
    async def health():
        return {"ok": True}

    @app.post("/api/login")
    async def login(r: dict, request: Request):
        ip = request.client.host
        recent = attempts[ip]
        while recent and recent[0] < now() - 60:
            recent.popleft()
        if len(recent) >= 15:
            raise HTTPException(429, "Wait a minute")
        key = digest(str(r.get("key", "")))
        ticket = app.state.ticket
        if (
            ticket
            and ip == "127.0.0.1"
            and ticket[1] > now()
            and secrets.compare_digest(key, ticket[0])
        ):
            match = db.data["keys"].get(ticket[2])
            app.state.ticket = None
        else:
            match = next((k for k in db.where("keys") if secrets.compare_digest(key, k["_hash"])), None)
            if not match:
                # A local CLI can issue a new key while the service is running.
                for i, blob in db.conn.execute("SELECT id,body FROM records WHERE kind='keys'"):
                    if i not in db.data["keys"]:
                        row = json.loads(blob)
                        db.data["keys"][i] = row
                        db.notify()
                        if secrets.compare_digest(key, row["_hash"]):
                            match = row
        if not match:
            recent.append(now())
            raise HTTPException(401, "Invalid access key")
        token = secrets.token_urlsafe(32)
        d = db.put(
            "devices",
            name=str(r.get("name") or "Browser")[:90],
            last=now(),
            key_id=match["id"],
            ip=ip,
            _hash=digest(token),
        )
        resp = JSONResponse({"id": d["id"]})
        resp.set_cookie(
            cookie, token, max_age=2592000, httponly=True, secure=secure, samesite="strict", path="/api"
        )
        return resp

    @app.post("/api/logout")
    async def logout(request: Request):
        db.remove("devices", request.state.device["id"])
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(cookie, path="/api")
        return resp

    @app.get("/api/state")
    async def state(request: Request):
        return await service.state(request.state.device["id"])

    @app.post("/api/action")
    async def action(r: dict):
        return await service.action(r)

    @app.get("/api/screens/{i}")
    async def screen(i: str):
        record = db.get("desktop", i)
        if not record.get("image"):
            raise HTTPException(404)
        return FileResponse(service.pc.screens / (i + ".png"), media_type="image/png")

    @app.get("/api/events")
    async def events(request: Request):
        async def stream():
            while session(request) and not app.state.stopping:
                try:
                    await asyncio.wait_for(db.event.wait(), 12)
                    await asyncio.sleep(0.09)
                    if session(request):
                        yield f"event: change\ndata: {db.rev}\n\n"
                except TimeoutError:
                    yield ": ping\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream")

    dist = ROOT / "web/dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="app")
    return app


def certificate(host):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = HOME / (host + ".key")
    crt = HOME / (host + ".cer")
    ca = HOME / (host + "-root.cer")
    lan = not ipaddress.ip_address(host).is_loopback
    dt = datetime.datetime.now(datetime.timezone.utc)
    renew = not (key.exists() and crt.exists() and (ca.exists() or not lan))
    if not renew:
        renew = x509.load_pem_x509_certificate(
            crt.read_bytes()
        ).not_valid_after_utc < dt + datetime.timedelta(days=1)
    if renew:
        private = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, host)])
        issuer = name
        signer = private
        if lan:
            # Only this leaf is signed. The issuing private key never leaves memory.
            signer = ec.generate_private_key(ec.SECP256R1())
            issuer = x509.Name(
                [x509.NameAttribute(x509.NameOID.COMMON_NAME, "SwarmDesk Local " + host)]
            )
            root = (
                x509.CertificateBuilder()
                .subject_name(issuer)
                .issuer_name(issuer)
                .public_key(signer.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(dt - datetime.timedelta(minutes=5))
                .not_valid_after(dt + datetime.timedelta(days=366))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(
                    x509.KeyUsage(False, False, False, False, False, True, True, False, False),
                    critical=True,
                )
                .add_extension(
                    x509.SubjectKeyIdentifier.from_public_key(signer.public_key()), critical=False
                )
                .sign(signer, hashes.SHA256())
            )
            ca.write_bytes(root.public_bytes(serialization.Encoding.DER))
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(issuer)
            .public_key(private.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(dt - datetime.timedelta(minutes=5))
            .not_valid_after(dt + datetime.timedelta(days=365))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(
                x509.KeyUsage(True, False, False, False, False, False, False, False, False),
                critical=True,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(private.public_key()), critical=False
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()), critical=False
            )
            .add_extension(
                x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(host))]),
                critical=False,
            )
            .add_extension(
                x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
            )
            .sign(signer, hashes.SHA256())
        )
        key.write_bytes(
            private.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    if lan:
        print("Phone certificate:", ca)
        print(
            "Root SHA256",
            x509.load_der_x509_certificate(ca.read_bytes()).fingerprint(hashes.SHA256()).hex(),
        )
    print(
        "TLS SHA256",
        x509.load_pem_x509_certificate(crt.read_bytes()).fingerprint(hashes.SHA256()).hex(),
    )
    return dict(ssl_certfile=str(crt), ssl_keyfile=str(key))


def grab_instance():
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = (HOME / "service.lock").open("a+b")
    lock.seek(0)
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    return lock


async def serve(app, db, args, host, url, ssl):
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=host,
            port=args.port,
            access_log=False,
            proxy_headers=False,
            timeout_graceful_shutdown=5,
            **ssl,
        )
    )
    address = HOME / "running.json"
    stop = HOME / "stop"
    stop.unlink(missing_ok=True)

    async def watch():
        while not server.started:
            await asyncio.sleep(0.15)
        address.write_text(json.dumps({"url": url, "pid": os.getpid()}))
        if not args.no_open:
            link = url
            if not args.lan:
                # A local, short-lived bootstrap code. The JS removes the fragment before making a request.
                raw = secrets.token_urlsafe(32)
                app.state.ticket = (digest(raw), now() + 60, next(iter(db.data["keys"])))
                link += "#key=" + raw
            await asyncio.to_thread(webbrowser.open, link)
        while not server.should_exit:
            await asyncio.sleep(0.4)
            if stop.exists():
                server.should_exit = True
        app.state.stopping = True
        db.notify()

    task = asyncio.create_task(watch())
    try:
        await server.serve()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        address.unlink(missing_ok=True)
        stop.unlink(missing_ok=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--lan", help="Private IPv4 of this machine, enables HTTPS")
    p.add_argument("--no-open", action="store_true")
    p.add_argument("--new-key", action="store_true")
    p.add_argument("--stop", action="store_true")
    p.add_argument("--cert")
    p.add_argument("--keyfile")
    args = p.parse_args()
    os.umask(0o077)
    host = args.lan or "127.0.0.1"
    if args.lan and not any(
        ipaddress.IPv4Address(host) in ipaddress.ip_network(n)
        for n in ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]
    ):
        p.error("Choose a private IPv4 address")
    lock = grab_instance()
    if args.stop:
        if lock is None:
            (HOME / "stop").touch()
            print("Stopping SwarmDesk")
        else:
            print("SwarmDesk is not running")
        return
    if lock is None and not args.new_key:
        address = HOME / "running.json"
        if not address.is_file():
            p.error("SwarmDesk is starting")
        target = json.loads(address.read_text())["url"]
        print("Already running:", target)
        if not args.no_open:
            webbrowser.open(target)
        return
    db = Store()
    if args.new_key or not db.data["keys"]:
        token = db.key(
            "Desktop", os.environ.pop("SWARMDESK_INITIAL_KEY", None) if not args.new_key else None
        )["key"]
        if args.new_key or sys.stdout.isatty():
            print("SwarmDesk access key (shown once):", token, flush=True)
    if args.new_key:
        return
    ssl = (
        {"ssl_certfile": args.cert, "ssl_keyfile": args.keyfile}
        if args.cert and args.keyfile
        else certificate(host)
        if args.lan
        else {}
    )
    url = ("https" if ssl else "http") + f"://{host}:{args.port}/"
    print("SwarmDesk", url, flush=True)
    app = create_app(db, host, args.port, bool(ssl))
    asyncio.run(serve(app, db, args, host, url, ssl))


if __name__ == "__main__":
    main()
