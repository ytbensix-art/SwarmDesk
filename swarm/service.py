import asyncio
import json
import math
import shutil
import subprocess
import time
from pathlib import Path

import psutil

from .computer import Computer
from .inference import Inference
from .storage import ROOT, clean, now, require
from .workspace import HIDDEN, Backups, diff, files, stamp

BINDIR = ROOT / ".runtime/engine/node_modules/@opencode/cli/bin"
EXE = next(
    (p for p in [BINDIR / "opencode.exe", BINDIR / "opencode"] if p.is_file()), BINDIR / "opencode"
)


def options(r, old=None):
    o = dict(mode="chat", reasoning="default", model="", access="restricted", goal=False, criteria="")
    o = {k: r.get(k, (old or {}).get(k, v)) for k, v in o.items()}
    require(
        o["mode"] in ["chat", "plan", "agent", "ultra"] and o["access"] in ["restricted", "auto", "full"],
        "Invalid mode",
    )
    require(o["reasoning"] in ["default", "off", "low", "medium", "high"], "Invalid reasoning level")
    require(
        isinstance(o["model"], str) and isinstance(o["criteria"], str) and type(o["goal"]) is bool,
        "Invalid fields",
    )
    return o


def rates():
    d = psutil.disk_io_counters()
    n = psutil.net_io_counters()
    return time.monotonic(), (
        d.read_bytes if d else 0,
        d.write_bytes if d else 0,
        n.bytes_recv,
        n.bytes_sent,
    )


def temperature():
    if shutil.which("nvidia-smi"):
        try:
            return int(
                subprocess.check_output(
                    ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
                    timeout=4,
                    creationflags=HIDDEN,
                ).splitlines()[0]
            )
        except (ValueError, OSError, subprocess.SubprocessError):
            pass
    return None


class Service:
    def __init__(self, db):
        self.db = db
        self.inf = Inference(db.home / "inference")
        self.backups = Backups(db)
        self.pc = Computer(db, self.backups)
        self.engine = dict(available=EXE.is_file(), version="")
        self.stats = dict(disk_read=0, disk_write=0, net_in=0, net_out=0, temperature=None)
        self.last = rates()
        self.team = None

    async def start(self):
        self.db.recover()
        if self.engine["available"]:
            version = await asyncio.to_thread(
                subprocess.check_output, [str(EXE), "--version"], creationflags=HIDDEN
            )
            self.engine["version"] = version.decode().strip()
        await self.inf.start()
        from .team import Team

        self.team = Team(self)
        self.tick = asyncio.create_task(self.clock())

    async def close(self):
        self.tick.cancel()
        await asyncio.gather(self.tick, return_exceptions=True)
        await self.team.close()
        await self.pc.stop()
        await self.inf.close()
        self.db.conn.close()

    async def state(self, me):
        info = await self.inf.status()
        g = (info["hardware"]["gpus"] or [{}])[0]
        mem = psutil.virtual_memory()
        v = g.get("total_mib")
        metrics = dict(
            self.stats,
            cpu=psutil.cpu_percent(),
            ram=mem.percent,
            ram_total=mem.total,
            ram_free=mem.available,
            gpu=g.get("util_percent"),
            vram_total=v * 1048576 if v else None,
            vram=round(100 - 100 * g["free_mib"] / v, 1) if v else None,
            queue=len(self.team.queue),
            active=sum(a["status"] == "running" for a in self.db.where("agents")),
        )
        return dict(
            self.db.public(),
            engine=self.engine,
            me=me,
            settings=self.db.settings,
            profiles=info["profiles"],
            nodes=info["nodes"],
            metrics=metrics,
            inference=info,
        )

    def chat(self, r):
        self.db.get("projects", r["project_id"])
        return self.db.put(
            "chats",
            project_id=r["project_id"],
            title=r.get("title") or "Новый чат",
            **options(r),
            updated=now(),
            plan="",
            status="idle",
            progress=0,
        )

    async def forget_chat(self, c):
        i = c["id"]
        await self.team.pause(c)
        await self.pc.stop(i)
        for k in ("messages", "communications", "agents", "runs", "approvals"):
            self.db.forget(k, chat_id=i)
        self.db.remove("chats", i)

    async def action(self, r):
        db = self.db
        op = r["op"]
        i = r.get("id", "")
        if op == "key.create":
            return db.key(r["name"])
        if op == "key.revoke":
            db.revoke(i)
        elif op == "device.revoke":
            db.remove("devices", i)
        elif op == "settings":
            db.save_settings(r)
            if not self.backups.lock.locked():
                self.backups.rotate()
            return db.settings
        elif op == "project.add":
            require(isinstance(r["path"], str) and r["path"].strip(), "Path required")
            p = Path(r["path"]).expanduser()
            require(p.is_absolute(), "Enter an absolute path")
            p = p.resolve()
            require(
                not db.home.is_relative_to(p) and not p.is_relative_to(db.home),
                "Keep app data outside projects",
            )
            if r.get("create"):
                p.mkdir(parents=True, exist_ok=True)
            require(p.is_dir(), "Folder not found")
            for item in db.where("projects"):
                if p == Path(item["path"]):
                    if item.get("_archived"):
                        db.put("projects", item, _archived=False, name=r.get("name") or item["name"])
                    return clean(item)
            return db.put("projects", name=r.get("name") or p.name, path=str(p))
        elif op == "project.remove":
            for c in db.where("chats", project_id=i):
                await self.forget_chat(c)
            db.forget("schedules", project_id=i)
            db.put("projects", db.get("projects", i), _archived=True)
        elif op == "chat.create":
            return self.chat(r)
        elif op == "chat.update":
            c = db.get("chats", i)
            opts = options(r, c)
            if any(c[k] != v for k, v in opts.items()):
                require(
                    not self.team.busy(c), "Pause the active run before changing mode or permissions"
                )
                if opts["access"] != c["access"]:
                    await self.pc.stop(i)
                for a in db.where("agents", chat_id=i):
                    if not a["parent_id"]:
                        db.put("agents", a, model=opts["model"])
            return clean(db.put("chats", c, title=r.get("title", c["title"]), updated=now(), **opts))
        elif op == "chat.delete":
            await self.forget_chat(db.get("chats", i))
        elif op in ("send", "pause", "resume", "agent.add", "agent.assign"):
            return await self.team.action(r)
        elif op == "approve":
            return self.pc.reply(i, r["allow"])
        elif op == "files" or op == "diff":
            path = db.path(r)
            return (
                await asyncio.to_thread(files, path, r.get("path", ""))
                if op == "files"
                else await asyncio.to_thread(diff, path)
            )
        elif op == "terminal":
            return await self.pc.terminal(db.get("chats", r["chat_id"]), r["command"])
        elif op in ("terminal.read", "terminal.stop", "terminal.input"):
            return await self.pc.term_control(op, r)
        elif op == "desktop":
            return await self.pc.desktop(db.get("chats", r["chat_id"]), r["action"], r.get("args", {}))
        elif op == "memory.save":
            if r.get("project_id"):
                db.project(r)
            require(r["text"].strip(), "Empty memory")
            return db.put(
                "memory",
                db.get("memory", i) if i else None,
                kind=r.get("kind", "note"),
                project_id=r.get("project_id", ""),
                text=r["text"],
            )
        elif op == "memory.clear":
            db.forget("memory")
        elif op in ("memory.delete", "extension.delete", "schedule.delete"):
            db.remove(op.split(".")[0] + "s" if op != "memory.delete" else "memory", i)
        elif op == "backup.create":
            return await self.backups.create(db.project(r))
        elif op == "backup.restore":
            return await self.backups.restore(i)
        elif op == "backup.delete":
            async with self.backups.lock:
                self.backups.drop(i)
        elif op == "schedule.save":
            prev = db.get("schedules", i) if i else {}
            v = {**prev, **r}
            p = db.project(v)
            interval = float(v["interval"])
            at = float(v["at"])
            require(
                interval >= 0 and math.isfinite(interval) and math.isfinite(at) and v["text"].strip(),
                "Invalid schedule",
            )
            condition = v.get("condition", "").strip()
            val = await asyncio.to_thread(stamp, Path(p["path"]), condition)
            return clean(
                db.put(
                    "schedules",
                    prev or None,
                    project_id=p["id"],
                    name=v["name"],
                    text=v["text"],
                    at=at,
                    interval=interval,
                    condition=condition,
                    enabled=bool(v.get("enabled", True)),
                    last=prev.get("last", 0),
                    status=prev.get("status", "idle"),
                    _stamp=val,
                    **options(v),
                )
            )
        elif op == "extension.add":
            p = Path(r["path"]).expanduser().resolve()
            k = r["kind"]
            require(
                p.exists() and k in ("mcp", "skill", "plugin", "tool") and r["name"].strip(),
                "Invalid extension",
            )
            if k == "tool":
                require(p.suffix == ".py" and p.is_file(), "Select a Python script")
            if k == "plugin":
                require(p.is_dir(), "Select an OpenCode plugin directory containing its entry point")
            if k == "skill":
                require(
                    (p / "SKILL.md").is_file() or (p.is_file() and p.name == "SKILL.md"),
                    "Select SKILL.md",
                )
            if k == "mcp":
                config = json.loads(p.read_text(encoding="utf-8-sig"))
                require(
                    config.get("type") in ("local", "remote"),
                    "Select a single OpenCode 2 MCP server JSON",
                )
            return db.put("extensions", kind=k, name=r["name"], path=str(p), enabled=True)
        elif op == "extension.toggle":
            return db.put("extensions", db.get("extensions", i), enabled=bool(r["enabled"]))
        else:
            raise ValueError("Unknown action")
        return {"ok": True}

    async def schedule(self):
        db = self.db
        for s in db.where("schedules", enabled=True):
            if s["at"] > now() or s.get("_retry", 0) > now():
                continue
            prior = db.data["chats"].get(s.get("chat_id"))
            if prior and prior["status"] in ("queued", "running", "waiting"):
                # Coalesce missed intervals while an earlier run still owns its workspace.
                continue
            try:
                value = await asyncio.to_thread(stamp, db.path(s), s["condition"])
                if not value or (s["condition"].startswith("changed:") and value == s.get("_stamp")):
                    continue
                if s["id"] not in db.data["schedules"] or not s["enabled"]:
                    continue
                c = self.chat({**s, "title": s["name"]})
                db.put(
                    "schedules",
                    s,
                    last=now(),
                    _stamp=value,
                    enabled=bool(s["interval"]),
                    at=now() + s["interval"],
                    status="queued",
                    chat_id=c["id"],
                )
                await self.team.action(dict(op="send", chat_id=c["id"], text=s["text"], priority=2))
            except Exception as e:
                db.put("schedules", s, status=str(e), _retry=now() + 30)
        for p in db.where("projects"):
            cfg = db.settings
            if p.get("_archived") or not cfg["backups"] or not cfg["interval"]:
                continue
            last = max(
                [b["created"] for b in db.where("backups", project_id=p["id"])]
                + [p.get("_attempt", p["created"])]
            )
            if now() - last >= cfg["interval"]:
                db.put("projects", p, _attempt=now())
                try:
                    await self.backups.create(p, "periodic")
                except Exception as e:
                    db.put("desktop", action="backup", detail=p["name"], output=str(e), image="")

    async def clock(self):
        n = 0
        while True:
            try:
                if not n % 5:
                    self.stats["temperature"] = await asyncio.to_thread(temperature)
                n += 1
                t, counters = await asyncio.to_thread(rates)
                last, old = self.last
                self.stats.update(
                    zip(
                        ("disk_read", "disk_write", "net_in", "net_out"),
                        (max(0, int((v - w) / (t - last))) for v, w in zip(counters, old)),
                    )
                )
                self.last = t, counters
                await self.schedule()
            except Exception as e:
                self.stats["error"] = str(e)
            await asyncio.sleep(1)
