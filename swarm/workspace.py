"""Workspace operations, snapshots and isolated parallel Git edits."""

import asyncio
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from .storage import ident, require

SKIP = {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def safe(root, path):
    root = Path(root).resolve()
    p = (root / path).resolve()
    require(p.is_relative_to(root), "Path is outside the project")
    return p


def linked(p):
    return p.is_symlink() or getattr(p, "is_junction", lambda: False)()


def files(root, path=""):
    p = safe(root, path)
    if p.is_dir():
        return {
            "items": [
                dict(
                    name=x.name,
                    path=x.relative_to(root).as_posix(),
                    dir=x.is_dir(),
                    size=x.stat().st_size,
                )
                for x in sorted(p.iterdir(), key=lambda i: (not i.is_dir(), i.name.lower()))
                if not linked(x)
            ]
        }
    require(p.is_file(), "File not found")
    with p.open("rb") as f:
        b = f.read(2**20 + 1)
    require(b"\0" not in b[:8192], "Binary file")
    return {
        "path": path,
        "text": b[: 2**20].decode("utf8", "replace") + ("\n[…]" if len(b) > 2**20 else ""),
    }


def walk(root):
    def fail(exc):
        raise exc

    for directory, dirs, names in os.walk(root, onerror=fail):
        d = Path(directory)
        dirs[:] = [x for x in dirs if x not in SKIP and not linked(d / x)]
        for name in names:
            p = d / name
            if name not in SKIP and not linked(p) and p.is_file():
                yield p


def git(root, *args, check=True, stdin=None, env=None, raw=False):
    r = subprocess.run(
        [
            "git",
            "-c",
            "core.hooksPath=" + os.devnull,
            "-c",
            "core.quotePath=false",
            "-c",
            "core.fsmonitor=false",
            "-C",
            str(root),
            *args,
        ],
        env=env,
        input=stdin,
        capture_output=True,
        creationflags=HIDDEN,
    )
    if r.returncode and check:
        raise ValueError(r.stderr.decode("utf8", "replace")[-1500:] or "Git failed")
    return r.stdout if raw else r.stdout.decode("utf8", "replace").strip()


def diff(root):
    status = git(root, "status", "--short")
    base = ["HEAD"] if git(root, "rev-parse", "--verify", "HEAD", check=False) else []
    return {
        "text": (status + "\n" + git(root, "diff", "--no-ext-diff", "--no-textconv", *base))[: 2**21]
    }


def stamp(root, condition):
    if not condition:
        return True
    if condition == "git:dirty":
        return bool(git(root, "status", "--porcelain", check=False))
    name, sep, path = condition.partition(":")
    require(sep and name in ("exists", "changed") and path, "Invalid condition")
    file = safe(root, path)
    if name == "exists":
        return file.exists()
    return str(file.stat().st_mtime_ns) if file.exists() else "missing"


class Backups:
    def __init__(self, db):
        self.db = db
        self.dir = db.home / "backups"
        self.dir.mkdir(exist_ok=True)
        self.lock = asyncio.Lock()

    def _pack(self, root, dest):
        require(root.is_dir(), "Missing project")
        require(not self.dir.is_relative_to(root), "Backup directory inside project")
        try:
            with zipfile.ZipFile(dest, "x", zipfile.ZIP_DEFLATED, compresslevel=2) as z:
                for p in walk(root):
                    z.write(p, p.relative_to(root).as_posix())
            return dest.stat().st_size
        except BaseException:
            dest.unlink(missing_ok=True)
            raise

    def _unpack(self, root, source):
        with zipfile.ZipFile(source) as z:
            require(z.testzip() is None, "Backup is damaged")
            for info in z.infolist():
                target = safe(root, info.filename)
                require(
                    not any(k in SKIP for k in target.relative_to(root).parts), "Protected directory"
                )
                require(
                    not any(
                        linked(x)
                        for x in [root / info.filename, *(root / info.filename).parents]
                        if x.is_relative_to(root)
                    ),
                    "Linked target",
                )
            for info in z.infolist():
                target = safe(root, info.filename)
                target.parent.mkdir(exist_ok=True, parents=True)
                with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
                    with z.open(info) as file:
                        shutil.copyfileobj(file, f)
                os.replace(f.name, target)

    def drop(self, i):
        self.db.get("backups", i)
        (self.dir / (i + ".zip")).unlink(missing_ok=True)
        self.db.remove("backups", i)

    def rotate(self):
        settings = self.db.settings
        rows = sorted(self.db.where("backups"), key=lambda x: x["created"])
        total = sum(x["size"] for x in rows)
        while rows and (len(rows) > settings["max_count"] or total > settings["max_bytes"]):
            r = rows.pop(0)
            self.drop(r["id"])
            total -= r["size"]

    async def create(self, p, reason="manual"):
        settings = self.db.settings
        if reason != "manual" and not (
            settings["backups"] and (reason == "periodic" or settings["before"])
        ):
            return
        async with self.lock:
            i = ident()
            dest = self.dir / (i + ".zip")
            size = await asyncio.to_thread(self._pack, Path(p["path"]), dest)
            if size > settings["max_bytes"]:
                dest.unlink()
                raise ValueError("Backup exceeds the storage limit")
            record = self.db.put("backups", id=i, project_id=p["id"], size=size, reason=reason)
            self.rotate()
            return record

    async def restore(self, i):
        async with self.lock:
            record = self.db.get("backups", i)
            root = Path(self.db.project(record)["path"])
            # Keep a recovery point before overwriting. Extra user files are retained.
            target = self.dir / (i + ".zip")
            rollback = ident()
            copy = self.dir / (rollback + ".zip")
            size = await asyncio.to_thread(self._pack, root, copy)
            if size > self.db.settings["max_bytes"]:
                copy.unlink()
                raise ValueError("Rollback copy exceeds budget")
            self.db.put(
                "backups", id=rollback, project_id=record["project_id"], size=size, reason="restore"
            )
            await asyncio.to_thread(self._unpack, root, target)
            self.rotate()
            return {"ok": True}


class Branch:
    """A detached snapshot including working changes. No edits to the user's index."""

    def __init__(self, root, folder):
        self.root = Path(root)
        self.folder = folder
        self.basefile = folder.parent / (folder.name + ".base")

    def open(self):
        if self.basefile.is_file():
            require((self.folder / ".git").is_file(), "Worktree missing")
            return self.folder
        self.folder.parent.mkdir(exist_ok=True, parents=True)
        top = Path(git(self.root, "rev-parse", "--show-toplevel")).resolve()
        require(top == self.root, "Open the repository root for parallel work")
        with tempfile.TemporaryDirectory(dir=self.folder.parent) as d:
            env = dict(
                os.environ,
                GIT_INDEX_FILE=str(Path(d) / "temp-index"),
                GIT_AUTHOR_NAME="SwarmDesk",
                GIT_AUTHOR_EMAIL="local@swarmdesk.invalid",
                GIT_COMMITTER_NAME="SwarmDesk",
                GIT_COMMITTER_EMAIL="local@swarmdesk.invalid",
            )
            head = git(top, "rev-parse", "--verify", "HEAD", check=False)
            if head:
                git(top, "read-tree", head, env=env)
            git(top, "add", "-A", env=env)
            tree = git(top, "write-tree", env=env)
            base = git(
                top,
                "commit-tree",
                tree,
                *(["-p", head] if head else []),
                "-m",
                "SwarmDesk working snapshot",
                env=env,
            )
        git(top, "worktree", "add", "--detach", str(self.folder), base)
        self.basefile.write_text(base)
        return self.folder

    def merge(self):
        base = self.basefile.read_text().strip()
        git(self.folder, "add", "-A")
        names = git(self.folder, "diff", "--cached", "--name-only", base).splitlines()
        patch = git(
            self.folder,
            "diff",
            "--binary",
            "--no-ext-diff",
            "--no-textconv",
            "--cached",
            base,
            raw=True,
        )
        if patch:
            try:
                git(self.root, "apply", "--check", "--whitespace=nowarn", "-", stdin=patch)
                git(self.root, "apply", "--whitespace=nowarn", "-", stdin=patch)
            except ValueError as e:
                raise ValueError(f"Integration conflict. Changes retained at {self.folder}\n{e}") from e
        git(self.root, "worktree", "remove", "--force", str(self.folder))
        self.basefile.unlink()
        return names
