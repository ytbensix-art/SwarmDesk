"""Run actual scheduler and storage with a recording queue in place of inference."""
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from swarm.service import Service
from swarm.storage import Store, now


@pytest_asyncio.fixture
async def desk(tmp_path):
    db = Store(tmp_path / "home")
    service = Service(db)
    service.team = AsyncMock()
    try:
        pid = (await service.action(dict(op="project.add", path=str(tmp_path / "project"),
                                         create=True)))["id"]
        yield service, pid, tmp_path / "project"
    finally:
        await service.inf.close()
        db.conn.close()


@pytest.mark.asyncio
async def test_schedule_exists_once(desk):
    service, pid, root = desk
    schedule = dict(op="schedule.save", name="QA once", project_id=pid, text="hello", mode="agent",
                    model="", reasoning="low", access="restricted", criteria="test", goal=True,
                    at=now() - 2, interval=0, condition="exists:ready.txt", enabled=True)
    saved = await service.action(schedule)
    await service.schedule()
    service.team.action.assert_not_awaited()
    assert not service.db.where("chats")
    (root / "ready.txt").write_text("ready")
    await service.schedule()
    await service.schedule()
    service.team.action.assert_awaited_once()
    queued = service.team.action.await_args.args[0]
    assert queued["op"] == "send" and queued["text"] == "hello"
    chat = service.db.get("chats", queued["chat_id"])
    assert chat["project_id"] == pid and chat["access"] == "restricted"
    assert chat["goal"] and chat["criteria"] == "test" and chat["mode"] == "agent"
    assert not service.db.get("schedules", saved["id"])["enabled"]


@pytest.mark.asyncio
async def test_repeat_on_change_and_periodic_backup(desk):
    service, pid, root = desk
    marker = root / "marker.txt"
    schedule = dict(op="schedule.save", name="QA repeat", project_id=pid, text="run", enabled=True,
                    at=now() - 2, interval=300, condition="changed:marker.txt")
    saved = await service.action(schedule)
    await service.schedule()
    service.team.action.assert_not_awaited()
    marker.write_text("ready")
    await service.schedule()
    service.team.action.assert_awaited_once()
    db = service.db
    stored = db.get("schedules", saved["id"])
    assert stored["enabled"] and stored["at"] > now()
    db.put("schedules", stored, at=now() - 1)
    await service.schedule()
    service.team.action.assert_awaited_once()
    marker.unlink()
    await service.schedule()
    assert service.team.action.await_count == 2
    db.save_settings(dict(interval=10, backups=True, before=False))
    db.put("projects", db.get("projects", pid), created=now() - 15)
    await service.schedule()
    await service.schedule()
    assert len(db.where("backups", project_id=pid, reason="periodic")) == 1
