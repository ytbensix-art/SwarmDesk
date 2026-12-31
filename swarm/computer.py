"""Audited computer tools. Desktop requests run in a separate process for COM isolation."""

import asyncio
import codecs
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import psutil

from .storage import ident, require
from .workspace import HIDDEN


def kill_tree(pid):
    try:
        parent = psutil.Process(pid)
        children = parent.children(recursive=True)
        for p in [*reversed(children), parent]:
            try:
                p.kill()
            except psutil.NoSuchProcess:
                pass
    except psutil.NoSuchProcess:
        pass


def environment():
    # Never pass the server's credentials, provider tokens or boot configuration to a tool.
    allowed = "path pathext windir systemroot systemdrive comspec programdata programfiles programfiles(x86) programw6432 temp tmp tmpdir appdata localappdata userprofile home username homedrive homepath user shell lang systemdrive display xauthority wayland_display dbus_session_bus_address xdg_runtime_dir term java_home cuda_path number_of_processors processor_architecture commonprogramfiles".split()
    return dict(
        {k: v for k, v in os.environ.items() if k.lower() in allowed},
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
    )


def inspect_project(root, command):
    """Interpret a closed set of queries directly, never as shell input."""
    if not isinstance(command, str) or not re.fullmatch(
        r"(?:pwd|Get-Location|(?:ls|dir|Get-ChildItem)(?: (?:[.]|src|docs|tests|web))?)", command
    ):
        return None
    root = Path(root)
    if not root.is_absolute() or str(root).startswith(("//", "\\\\")):
        return None
    try:
        if root.resolve(strict=True) != root or not root.is_dir():
            return None
        if os.name == "nt":
            import ctypes

            if ctypes.windll.kernel32.GetDriveTypeW(root.anchor) != 3:
                return None
        if command in ("pwd", "Get-Location"):
            return str(root)
        folder = root / (command.partition(" ")[2] or ".")
        if folder.is_symlink() or getattr(folder, "is_junction", lambda: False)():
            return None
        if folder.resolve(strict=True) != folder or not folder.is_dir():
            return None
        if folder != root and folder.is_mount():
            return None
        names = []
        with os.scandir(folder) as entries:
            for entry in entries:
                name = entry.name
                if name.startswith(".") or re.search(
                    r"secret|password|credential|token|private|auth|key|[.](pem|pfx|p12|env|kdbx)$",
                    name,
                    re.I,
                ):
                    continue
                names.append(name.encode("utf-8", "replace").decode("utf-8"))
                if len(names) == 2000:
                    names.append("…")
                    break
        return "\n".join(sorted(names))
    except (OSError, RuntimeError):
        return None


class Computer:
    def __init__(self, db, backups):
        self.db = db
        self.backups = backups
        self.requests = {}
        self.jobs = {}
        self.tasks = {}
        self.screens = db.home / "screens"
        self.screens.mkdir(exist_ok=True)
        self.lock = asyncio.Lock()

    def spawn(self, i, c, coro):
        t = asyncio.create_task(coro)
        self.tasks[i] = (t, c["id"])
        t.add_done_callback(lambda _: self.tasks.pop(i, None))

    async def stop(self, chat_id=None):
        tasks = [t for t, cid in list(self.tasks.values()) if not chat_id or cid == chat_id]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def ask(self, c, a, action, detail):
        future = asyncio.get_running_loop().create_future()
        q = self.db.put(
            "approvals", chat_id=c["id"], agent_id=a["id"] if a else "", action=action, detail=detail
        )
        i = q["id"]
        self.requests[i] = future
        if a:
            self.db.put("agents", a, status="waiting")
        try:
            return await future
        finally:
            self.requests.pop(i, None)
            self.db.remove("approvals", i)
            if a and a["status"] == "waiting":
                self.db.put("agents", a, status="running")

    def reply(self, i, allow):
        require(type(allow) is bool and i in self.requests, "Invalid approval")
        q = self.db.get("approvals", i)
        self.db.put(
            "desktop",
            action="permit" if allow else "reject",
            detail=q["action"] + " " + q["detail"],
            output="",
            image="",
            chat_id=q["chat_id"],
        )
        self.requests.pop(i).set_result(allow)
        self.db.remove("approvals", i)
        return {"ok": True}

    async def terminal(self, c, command):
        require(isinstance(command, str) and command.strip(), "Command required")
        i = ident()
        root = self.db.path(c)
        if c["access"] == "auto":
            output = inspect_project(root, command)
            if output is not None:
                self.db.put(
                    "desktop",
                    action="terminal",
                    chat_id=c["id"],
                    detail=command,
                    output=output[-4096:],
                    image="",
                )
                job = self.jobs[i] = dict(id=i, status="done", pending=False, code=0, text=output)
                return dict(job)
        pending = c["access"] != "full"
        job = self.jobs[i] = dict(
            id=i, text="", status="waiting" if pending else "queued", code=None, pending=pending
        )

        async def worker():
            p = None
            try:
                if pending and not await self.ask(c, None, "terminal", f"{root}\n{command}"):
                    job.update(status="denied", code=-1)
                    return
                job.update(status="running", pending=False)
                await self.backups.create(self.db.project(c), "terminal")
                shell = (
                    [
                        shutil.which("pwsh") or "powershell.exe",
                        "-NoLogo",
                        "-NoProfile",
                        "-NonInteractive",
                        "-Command",
                        "[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); "
                        + command
                        + "; if ($null -ne $LASTEXITCODE) {exit $LASTEXITCODE} elseif (!$?) {exit 1}",
                    ]
                    if os.name == "nt"
                    else ["/bin/sh", "-c", command]
                )
                p = await asyncio.create_subprocess_exec(
                    *shell,
                    cwd=root,
                    env=environment(),
                    stdin=-1,
                    stdout=-1,
                    stderr=-2,
                    creationflags=HIDDEN,
                )
                job["_proc"] = p
                decoder = codecs.getincrementaldecoder("utf-8")("replace")
                while b := await p.stdout.read(8192):
                    job["text"] = (job["text"] + decoder.decode(b))[-(2**21) :]
                job.update(code=await p.wait(), status="done")
            except asyncio.CancelledError:
                if p and p.returncode is None:
                    kill_tree(p.pid)
                    await p.wait()
                job.update(status="paused", code=-1)
            except Exception as e:
                job.update(status="error", text=str(e), code=-1)
            finally:
                job.pop("_proc", None)
                job.update(pending=False)
                self.db.put(
                    "desktop",
                    action="terminal",
                    chat_id=c["id"],
                    detail=command,
                    output=job["text"][-4096:],
                    image="",
                )

        self.spawn(i, c, worker())
        return dict(job)

    async def term_control(self, op, r):
        i = r["id"]
        require(i in self.jobs, "Unknown job")
        job = self.jobs[i]
        if op == "terminal.input":
            require("_proc" in job, "Not running")
            p = job["_proc"]
            p.stdin.write(r["text"].encode())
            await p.stdin.drain()
        if op == "terminal.stop" and i in self.tasks:
            t = self.tasks[i][0]
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
            if job["code"] is None:
                job.update(pending=False, status="paused", code=-1)
        return {k: v for k, v in job.items() if not k.startswith("_")}

    async def desktop(self, c, action, args, a=None):
        require(
            action in "windows tree focus invoke launch keys type click move scroll screenshot".split(),
            "Unknown action",
        )
        detail = json.dumps(args, ensure_ascii=False)
        i = ident()

        async def run():
            output, image = "", ""
            try:
                if c["access"] != "full" and not await self.ask(c, a, action, detail):
                    output = "Rejected"
                    return {"output": output}
                async with self.lock:
                    if action == "launch":
                        child = subprocess.Popen([args["path"]], cwd=self.db.path(c), env=environment())
                        output = f"PID {child.pid}"
                    else:
                        path = self.screens / (i + ".png")
                        p = await asyncio.create_subprocess_exec(
                            sys.executable,
                            "-I",
                            str(Path(__file__).with_name("desktop.py")),
                            stdin=-1,
                            stdout=-1,
                            stderr=-1,
                            creationflags=HIDDEN,
                            env=environment(),
                        )
                        try:
                            out, err = await asyncio.wait_for(
                                p.communicate(json.dumps([action, args, str(path)]).encode()), 45
                            )
                        finally:
                            if p.returncode is None:
                                kill_tree(p.pid)
                        require(p.returncode == 0, err.decode("utf8", "replace")[-800:])
                        output = out.decode("utf8", "replace")
                        if action == "screenshot" and path.is_file():
                            image = "/api/screens/" + i
                return {"output": output, "image": image}
            except Exception as e:
                output = str(e)
                if a or c["access"] == "full":
                    raise
                return {"output": output}
            finally:
                self.db.put(
                    "desktop",
                    id=i,
                    action=action,
                    chat_id=c["id"],
                    detail=detail,
                    output=output,
                    image=image,
                )

        if a or c["access"] == "full":
            return await run()
        self.spawn(i, c, run())
        return {"pending": True, "id": i}
