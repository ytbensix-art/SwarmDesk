"""Single-writer, local SQLite state. Only the application event loop modifies records."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(os.getenv("SWARMDESK_HOME", Path.home() / ".swarmdesk")).expanduser().resolve()
COLLECTIONS = "keys devices projects chats agents messages communications approvals memory backups schedules desktop extensions".split()
DEFAULTS = dict(
    memory=True,
    backups=True,
    before=True,
    interval=3600,
    max_bytes=2 * 1024**3,
    max_count=10,
    depth=2,
    children=4,
    auto_model=False,
    parallel=2,
)


def ident():
    return secrets.token_hex(12)


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def now():
    return time.time()


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def clean(d):
    return {k: v for k, v in d.items() if not k.startswith("_")}


class Store:
    def __init__(self, home=HOME):
        self.home = home
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.conn = sqlite3.connect(home / "state.sqlite", isolation_level=None)
        self.conn.executescript("""PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;
        CREATE TABLE IF NOT EXISTS records (kind TEXT,id TEXT,body TEXT,PRIMARY KEY(kind,id));""")
        self.rev = 0
        self.event = asyncio.Event()
        self.data = {k: {} for k in COLLECTIONS + ["settings", "runs", "secrets"]}
        for kind, i, body in self.conn.execute("SELECT kind,id,body FROM records ORDER BY rowid"):
            self.data[kind][i] = json.loads(body)
        self.settings = {**DEFAULTS, **self.data["settings"].get("config", {})}
        self.settings.pop("id", None)
        self.settings.pop("created", None)

    def notify(self):
        self.rev += 1
        self.event.set()
        self.event = asyncio.Event()

    def put(self, kind, record=None, /, **fields):
        item = record if record is not None else {"id": ident(), "created": now()}
        item.update(fields)
        i = item["id"]
        self.conn.execute(
            "INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body",
            (kind, i, json.dumps(item, ensure_ascii=False, allow_nan=False)),
        )
        self.data[kind][i] = item
        if kind != "devices" or not record:
            self.notify()
        return item

    def save_settings(self, fields):
        changed = {}
        for k, v in fields.items():
            if k not in DEFAULTS:
                continue
            require(type(v) is type(DEFAULTS[k]), f"Invalid {k}")
            if type(v) is int:
                require(v >= (0 if k in ("depth", "children", "interval") else 1), f"Invalid {k}")
            changed[k] = v
        self.settings.update(changed)
        self.put("settings", {"id": "config", **self.settings})
        return self.settings

    def remove(self, kind, i):
        self.conn.execute("DELETE FROM records WHERE kind=? AND id=?", (kind, i))
        self.data[kind].pop(i, None)
        self.notify()

    def forget(self, kind, /, **fields):
        for row in self.where(kind, **fields):
            self.remove(kind, row["id"])

    def where(self, kind, /, **fields):
        return [v for v in self.data[kind].values() if all(v.get(k) == x for k, x in fields.items())]

    def get(self, kind, i):
        if i not in self.data[kind]:
            raise ValueError(f"{kind}: unknown id")
        return self.data[kind][i]

    def public(self):
        def visible(row):
            if row.get("_archived"):
                return False
            project = self.data["projects"].get(row.get("project_id"))
            return not (project and project.get("_archived"))

        return {k: [clean(x) for x in self.data[k].values() if visible(x)] for k in COLLECTIONS}

    def key(self, name, raw=None):
        raw = raw or "sw_" + secrets.token_urlsafe(32)
        require(len(raw) >= 32, "Use a random key of at least 32 characters")
        key = self.put("keys", name=name, _hash=digest(raw))
        return dict(id=key["id"], key=raw)

    def revoke(self, i):
        self.get("keys", i)
        require(len(self.data["keys"]) > 1, "Create a replacement key first")
        self.forget("devices", key_id=i)
        self.remove("keys", i)

    def msg(self, c, role, text, a=None, **extra):
        return self.put(
            "messages",
            chat_id=c["id"],
            agent_id=a["id"] if a else "",
            role=role,
            text=text,
            **dict({"tool": "", "status": "", "input": ""}, **extra),
        )

    def project(self, c):
        return self.get("projects", c["project_id"])

    def path(self, c):
        return Path(self.project(c)["path"])

    def recover(self):
        self.forget("approvals")
        for kind in ("chats", "agents", "runs"):
            for row in self.where(kind):
                if row.get("status") in ("queued", "running", "waiting"):
                    self.put(kind, row, status="paused")
        for row in self.where("devices"):
            if now() - row["last"] > 30 * 86400 or row["key_id"] not in self.data["keys"]:
                self.remove("devices", row["id"])
        for row in self.where("messages", status="running"):
            self.put("messages", row, status="paused")
