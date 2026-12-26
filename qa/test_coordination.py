"""Exercise scheduling and approvals with real SQLite and no model or shell process."""

import asyncio

import pytest
import pytest_asyncio

from swarm.service import Service
from swarm.storage import Store, now
from swarm.team import BUSY, Team


async def until(ready):
    async with asyncio.timeout(2):
        while not ready():
            await asyncio.sleep(0.01)


@pytest_asyncio.fixture
async def controller(tmp_path, monkeypatch):
    db = Store(tmp_path / "home")
    service = Service(db)
    team = service.team = Team(service)

    async def controlled(chat, agent, priority, resume):
        if agent["task"] == "quick reply":
            return
        await service.pc.ask(chat, agent, "shell", "test approval only")

    monkeypatch.setattr(team, "execute", controlled)
    pid = (await service.action(dict(op="project.add", path=str(tmp_path / "test"), create=True)))["id"]
    try:
        yield service, pid
    finally:
        await team.close()
        await service.pc.stop()
        await service.inf.close()
        db.conn.close()


async def waiting_child(service, chat):
    record = await service.action(
        dict(op="agent.add", chat_id=chat["id"], role="Tester", name="Worker", task="original task")
    )
    agent = service.db.get("agents", record["id"])
    await until(lambda: agent["status"] == "waiting")
    return agent


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["help", "transfer"])
async def test_peer_message_does_not_restart_paused_agent(controller, action):
    service, pid = controller
    team, db = service.team, service.db
    chat = service.chat(dict(project_id=pid, mode="agent", access="restricted"))
    child = await waiting_child(service, chat)
    db.put("agents", child, _phase="join")
    original_request, = db.where("approvals", agent_id=child["id"])
    await service.action(dict(op="pause", chat_id=chat["id"], agent_id=child["id"]))
    assert child["status"] == "paused"
    assert not db.where("approvals")
    with pytest.raises(ValueError):
        await service.action(dict(op="approve", id=original_request["id"], allow=True))
    peer = await waiting_child(service, chat)
    await team.bridge(
        chat, peer, "team", dict(action=action, target=child["id"], text="more"), db.path(chat)
    )
    await asyncio.sleep(0)
    assert child["status"] == "paused" and child["id"] not in team.live
    assert child["task"] == "original task" and child["_phase"] == "join"
    assert db.where("communications", to_id=child["id"], kind=action)
    assert any("more" in update for update in child["_inbox"])
    assert not db.where("approvals", agent_id=child["id"])
    await service.action(dict(op="resume", chat_id=chat["id"], agent_id=child["id"]))
    await until(lambda: child["status"] == "waiting")
    assert len(db.where("approvals", agent_id=child["id"])) == 1


@pytest.mark.asyncio
async def test_root_completion_does_not_hide_child_approval(controller):
    service, pid = controller
    team, db = service.team, service.db
    chat = service.chat(dict(project_id=pid, mode="agent"))
    child = await waiting_child(service, chat)
    lead = team.root(chat)
    await service.action(dict(op="send", chat_id=chat["id"], text="quick reply"))
    await until(lambda: lead["id"] not in team.live)
    assert child["status"] == "waiting" and team.busy(chat)
    assert chat["status"] in BUSY and chat["progress"] < 100
    await service.action(dict(op="pause", chat_id=chat["id"]))
    assert not db.where("approvals") and not team.busy(chat)
    assert chat["status"] == child["status"] == "paused"


@pytest.mark.asyncio
async def test_immediate_pause_before_first_worker_tick(controller):
    service, pid = controller
    chat = service.chat(dict(project_id=pid, mode="agent"))
    child = await service.action(
        dict(op="agent.add", chat_id=chat["id"], name="QA", role="Tester", task="initial task")
    )
    # Cancel before Team.run has had a chance to enter its try/finally block.
    await service.action(dict(op="pause", chat_id=chat["id"], agent_id=child["id"]))
    assert service.db.get("agents", child["id"])["status"] == "paused"
    assert not service.team.busy(chat) and not service.db.where("approvals")
    assert chat["status"] == "paused"


@pytest.mark.asyncio
async def test_schedule_waiting_for_permission_does_not_overlap(controller):
    service, pid = controller
    db = service.db
    saved = await service.action(
        dict(
            op="schedule.save",
            project_id=pid,
            name="repeat",
            text="test approval",
            mode="agent",
            access="restricted",
            interval=60,
            at=now() - 1,
        )
    )
    entry = db.get("schedules", saved["id"])
    await service.schedule()
    await until(lambda: bool(db.where("approvals")))
    first = entry["chat_id"]
    db.put("schedules", entry, at=now() - 1)
    await service.schedule()
    await asyncio.sleep(0)
    assert len(db.where("chats")) == 1 and entry["chat_id"] == first
    assert len(db.where("approvals")) == 1
    request, = db.where("approvals")
    await service.action(dict(op="approve", id=request["id"], allow=False))
    await until(lambda: not service.team.live)
    assert not db.where("approvals")
    db.put("schedules", entry, at=now() - 1)
    await service.schedule()
    await until(lambda: bool(db.where("approvals")))
    assert entry["chat_id"] != first and len(db.where("chats")) == 2
