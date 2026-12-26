"""Deterministic orchestration tests.

Only model leases and the work performed in a slot are replaced. Chat actions,
queueing, hierarchy, assignment, pausing, SQLite and event handling are real.
"""
import asyncio
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio

from swarm.service import Service
from swarm.storage import Store
from swarm.team import Team


async def until(predicate):
    async with asyncio.timeout(4):
        while not predicate():
            await asyncio.sleep(.03)


@pytest_asyncio.fixture
async def desk(tmp_path, monkeypatch):
    db = Store(tmp_path / "home")
    service = Service(db)
    team = service.team = Team(service)
    service.inf.profiles = {"qa": {"id": "qa", "name": "QA", "path": "in-memory"}}
    complete = asyncio.Event()

    @asynccontextmanager
    async def fake_lease(profile):
        assert profile == "qa"
        yield object()

    async def fake_work(chat, agent, priority, resume):
        async with team.slot(chat, agent, priority):
            await complete.wait()
            db.put("agents", agent, result="finished " + agent["task"])

    monkeypatch.setattr(service.inf, "lease", fake_lease)
    monkeypatch.setattr(team, "execute", fake_work, raising=False)
    db.save_settings({"parallel": 1, "children": 2, "depth": 2})
    pid = (await service.action(dict(op="project.add", path=str(tmp_path / "local"), create=True)))["id"]
    c = service.chat(dict(project_id=pid, mode="agent", model="qa"))
    try:
        yield service, c, complete
    finally:
        await team.close()
        await service.inf.close()
        db.conn.close()


@pytest.mark.asyncio
async def test_pause_resume_and_inbox(desk):
    service, chat, complete = desk
    team, db = service.team, service.db
    cid = chat["id"]
    root_id = (await service.action({"op": "send", "chat_id": cid, "text": "long task"}))["id"]
    root = db.get("agents", root_id)
    await until(lambda: root["status"] == "running")
    assert chat["title"] == "long task"
    queued = await service.action({"op": "send", "chat_id": cid, "text": "more detail"})
    assert queued["queued"] and root["_inbox"] == ["more detail"]
    assert len(db.where("messages", chat_id=cid, role="user")) == 2
    with pytest.raises(ValueError):
        await service.action({"op": "chat.update", "id": cid, "access": "full"})
    assert chat["access"] == "restricted"
    await service.action({"op": "pause", "chat_id": cid})
    assert chat["status"] == root["status"] == "paused"
    assert not team.running and not team.live
    await service.action({"op": "resume", "chat_id": cid})
    await until(lambda: root["status"] == "running")
    assert root["_inbox"] == ["more detail"]
    complete.set()
    await until(lambda: not team.live)
    assert root["status"] == chat["status"] == "done"
    assert chat["progress"] == 100 and root["result"] == "finished long task"


@pytest.mark.asyncio
async def test_hierarchy_limits_and_messages(desk):
    service, chat, complete = desk
    team, db = service.team, service.db
    cid = chat["id"]
    root = team.root(chat)
    async def add(parent, name):
        result = await service.action(dict(op="agent.add", chat_id=cid, parent_id=parent["id"],
                                           task="review", name=name, role="reviewer", model=""))
        return db.get("agents", result["id"])
    a = await add(root, "A")
    b = await add(root, "B")
    grandchild = await add(a, "A.1")
    assert a["parent_id"] == b["parent_id"] == root["id"]
    assert grandchild["parent_id"] == a["id"]
    with pytest.raises(ValueError):
        await add(root, "excess")
    with pytest.raises(ValueError):
        await add(grandchild, "too deep")
    other = service.chat(dict(project_id=chat["project_id"]))
    with pytest.raises(ValueError):
        team.member(other, a["id"])
    await until(lambda: len(team.running) == 1 and len(team.queue) == 2)
    assert len(db.where("communications", kind="assign")) == 3
    await service.action(dict(op="pause", chat_id=cid, agent_id=a["id"]))
    assert a["status"] == grandchild["status"] == "paused"
    assert b["status"] in ("running", "queued")
    complete.set()
    await until(lambda: b["status"] == "done")
    await service.action(dict(op="resume", chat_id=cid))
    await until(lambda: not team.live)
    assert a["status"] == grandchild["status"] == "done"
    assert len(db.where("communications", kind="result")) == 3
    await service.action(dict(op="agent.assign", id=a["id"], task="retest", role="QA"))
    await until(lambda: not team.live)
    assert a["role"] == "QA" and a["result"] == "finished retest"
    assert db.where("messages", agent_id=a["id"])[-1]["text"] == "retest"


@pytest.mark.asyncio
async def test_memory_is_scoped_and_disable_blocks_recall_and_tools(desk):
    service, chat, _ = desk
    team, db = service.team, service.db
    agent = team.root(chat)
    db.put("memory", kind="note", project_id="", text="global-1")
    db.put("memory", kind="note", project_id="another", text="foreign-2")
    path = db.path(chat)
    await team.bridge(chat, agent, "remember", {"text": "local-3"}, path)
    prompt = team.context(chat, agent)
    assert "global-1" in prompt and "local-3" in prompt and "foreign-2" not in prompt
    db.save_settings({"memory": False})
    assert "local-3" not in team.context(chat, agent)
    assert "global-1" not in team.context(chat, agent)
    with pytest.raises(ValueError):
        await team.bridge(chat, agent, "remember", {"text": "disabled"}, path)
    assert not db.where("memory", text="disabled")


@pytest.mark.asyncio
async def test_agent_message_delivery_and_tool_permissions(desk):
    service, chat, _ = desk
    team, db = service.team, service.db
    parent = team.root(chat)
    child = team.create(chat, parent, name="Tester")
    path = db.path(chat)
    await team.bridge(chat, child, "team", dict(action="report", text="first check"), path)
    inbox = await team.bridge(chat, parent, "team", dict(action="inbox"), path)
    assert inbox[-1]["from_id"] == child["id"] and inbox[-1]["text"] == "first check"
    with pytest.raises(ValueError):
        await team.bridge(chat, parent, "team", dict(action="delegate", text="new"), path)
    for mode in ("chat", "plan"):
        await service.action(dict(op="chat.update", id=chat["id"], mode=mode))
        with pytest.raises(ValueError):
            await team.bridge(chat, child, "library", dict(action="list"), path)


@pytest.mark.asyncio
@pytest.mark.parametrize("selected", ["chat", "plan"])
async def test_paused_ultra_resumes_read_only_after_mode_change(desk, monkeypatch, selected):
    from swarm import opencode

    service, chat, _ = desk
    team, db = service.team, service.db
    modes = []

    class RecordingTurn:
        tools = []
        exits = []

        def __init__(self, owner, c, a, lm, path, mode):
            modes.append(mode)

        async def run(self, prompt):
            return "read-only check"

    monkeypatch.setattr(opencode, "Turn", RecordingTurn)
    await service.action(dict(op="chat.update", id=chat["id"], mode="ultra"))
    lead = team.root(chat)
    child = team.create(chat, lead, name="Worker")
    db.put("agents", child, status="done", result="checked")
    db.put("chats", chat, status="paused")
    db.put("agents", lead, status="paused", _phase="join", _children=[child["id"]], task="test")
    await service.action(dict(op="chat.update", id=chat["id"], mode=selected))
    await Team.execute(team, chat, lead, 0, True)
    reviewer = team.create(chat, lead, name="Reviewer", task="review", system=True)
    db.put("agents", reviewer, _review=True, status="paused")
    await Team.execute(team, chat, reviewer, 0, True)
    assert modes and set(modes) == {selected}
    assert not db.where("backups", reason="agent")
