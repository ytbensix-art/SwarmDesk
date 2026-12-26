"""End-to-end local acceptance. Opt in with SWARMDESK_LIVE=1."""

import asyncio
import json
import os
import subprocess
from pathlib import Path

import pytest

from swarm.service import Service
from swarm.storage import Store, now
from swarm.team import review_problem

live = pytest.mark.skipif(os.getenv("SWARMDESK_LIVE") != "1", reason="Local OpenCode + CUDA test")


@pytest.mark.parametrize(
    "answer,tools,code,success",
    [
        ("VERDICT: PASS", ["read", "shell"], 0, True),
        ("**VERDICT: PASS**", ["shell"], 0, True),
        ("VERDICT: PASS", ["shell"], 1, False),
        ("VERDICT: FAIL\nVERDICT: PASS", ["read"], 0, False),
        ("Do not assume VERDICT: PASS", ["read", "shell"], 0, False),
        ("VERDICT: PASS", ["skill"], None, False),
        ("VERDICT: PASS", ["read"], None, False),
    ],
)
def test_review_gate(answer, tools, code, success):
    r = {
        "result": answer,
        "_evidence": tools,
        "_exits": [] if code is None else [{"command": "pytest", "code": code}],
    }
    assert (not review_problem("Run pytest", r)) == success


async def service_for(tmp_path):
    db = Store(tmp_path / "home")
    service = Service(db)
    await service.start()
    p = await service.action(dict(op="project.add", create=True, path=str(tmp_path / "workspace")))
    return service, p


async def finish(service, c, allowed=()):
    db = service.db
    async with asyncio.timeout(600):
        while service.team.busy(c):
            for q in db.where("approvals", chat_id=c["id"]):
                ok = q["action"] == "shell" and json.loads(q["detail"])["resources"] in [
                    [cmd] for cmd in allowed
                ]
                print("Decision", q["action"], q["detail"][:120], ok, flush=True)
                service.pc.reply(q["id"], ok)
            await asyncio.sleep(0.25)
    rows = db.where("agents", chat_id=c["id"])
    print([(a["role"], a["status"], a["tools"], a["result"][-80:]) for a in rows], flush=True)
    assert c["status"] == "done", c
    return rows


@live
@pytest.mark.asyncio
async def test_nested_delegation(tmp_path):
    s, p = await service_for(tmp_path)
    try:
        db = s.db
        folder = Path(p["path"])
        (folder / "fact.txt").write_text("Lime_905")
        c = s.chat(dict(project_id=p["id"], mode="ultra", reasoning="off"))
        root = s.team.root(c)
        job = await s.action(
            dict(
                op="agent.add",
                chat_id=c["id"],
                parent_id=root["id"],
                name="Coordinator",
                role="Coordinator",
                task='Use desk_team with action=delegate exactly once and role=Reader and text="Use read on fact.txt. Send the value to the lead via desk_team action=report and then finish. Do not delegate." Then reply "Scheduled". Do not read the file yourself. Do not poll.',
            )
        )
        agents = await finish(s, c)
        child = next(a for a in agents if a["parent_id"] == job["id"])
        assert child["_depth"] == 2 and "read" in child["tools"]
        assert any(
            "Lime_905" in x["text"]
            for x in db.where("communications", from_id=child["id"], to_id=root["id"], kind="report")
        )
        assert len({sess for a in agents for sess in a.get("_sessions", {}).values()}) >= 2
    finally:
        await s.close()


@live
@pytest.mark.asyncio
async def test_ultra_real_git_and_review(tmp_path):
    s, p = await service_for(tmp_path)
    try:
        db = s.db
        folder = Path(p["path"])
        subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
        c = s.chat(
            dict(
                project_id=p["id"],
                mode="ultra",
                goal=True,
                reasoning="off",
                criteria="unittest must assert add(5,9) returns 14. Verify only with python -m unittest test_sum.",
            )
        )
        await s.action(
            dict(
                op="send",
                chat_id=c["id"],
                text="Create sum.py with add(a,b) returning a+b and test_sum.py with unittest for 5+9=14. The only permitted shell command is python -m unittest test_sum. Execute it. Do not create other files.",
            )
        )
        commands = [
            "python -m unittest test_sum",
            "python -m unittest test_sum -v",
            "python -m unittest -v test_sum",
            "python -m unittest",
            "python -m unittest -v",
            "python -m unittest test_sum.py",
            "python test_sum.py",
            'python -c "from sum import add; print(add(5, 9))"',
            'python -c "from sum import add; print(add(5,9))"',
        ]
        rows = await finish(s, c, commands)
        assert (folder / "sum.py").is_file() and (folder / "test_sum.py").is_file()
        assert any(a["parent_id"] and not a["_system"] for a in rows)
        qa = [a for a in rows if a["_review"]][-1]
        assert qa["tests"] and not review_problem("Run unittest", qa)
        assert c["progress"] == 100 and c["plan"] and db.where("memory", project_id=p["id"])
        assert (
            len(
                subprocess.check_output(["git", "worktree", "list", "--porcelain"], cwd=folder).split(
                    b"worktree "
                )
            )
            == 2
        )
    finally:
        await s.close()


@live
@pytest.mark.asyncio
async def test_background_schedule_restart(tmp_path):
    s, p = await service_for(tmp_path)
    try:
        event = await s.action(
            dict(
                op="schedule.save",
                project_id=p["id"],
                name="Nightly",
                mode="chat",
                interval=0,
                at=now(),
                condition="exists:ready.txt",
                text="List all integers from 1 to 160. Finish with READY.",
            )
        )
        await asyncio.sleep(1.6)
        assert not s.db.where("chats")
        (Path(p["path"]) / "ready.txt").write_text("ok")
        async with asyncio.timeout(120):
            while not any(
                m["role"] == "assistant" and m["status"] == "running" for m in s.db.where("messages")
            ):
                await asyncio.sleep(0.05)
        cid = s.db.get("schedules", event["id"])["chat_id"]
    finally:
        await s.close()
    s, _ = await service_for(tmp_path)
    try:
        c = s.db.get("chats", cid)
        assert c["status"] == "paused"
        await asyncio.sleep(1.2)
        assert not s.team.live
        await s.action(dict(op="resume", chat_id=cid))
        rows = await finish(s, c)
        assert "READY" in rows[0]["result"] and "160" in rows[0]["result"]
        assert len(s.db.where("chats")) == 1
    finally:
        await s.close()


@live
@pytest.mark.asyncio
async def test_project_guide(tmp_path):
    s, p = await service_for(tmp_path)
    try:
        folder = Path(p["path"])
        marker = "GUIDE_" + os.urandom(4).hex()
        (folder / "AGENTS.md").write_text(
            f"When asked for the workspace marker, reply exactly {marker}.", encoding="utf8"
        )
        c = s.chat(dict(project_id=p["id"], mode="chat", reasoning="off"))
        await s.action(dict(op="send", chat_id=c["id"], text="What is the workspace marker?"))
        agents = await finish(s, c)
        assert marker in agents[0]["result"]
        assert not agents[0]["tools"]
    finally:
        await s.close()
