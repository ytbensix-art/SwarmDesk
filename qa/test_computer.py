"""Exercise the real child processes directly before testing the HTTP paths."""
import asyncio

import pytest

from swarm.computer import Computer, environment
from swarm.storage import Store
from swarm.workspace import Backups


@pytest.fixture
def computer(tmp_path):
    db = Store(tmp_path / "qa")
    root = tmp_path / "project"
    root.mkdir()
    project = db.put("projects", path=str(root))
    chat = db.put("chats", access="restricted", project_id=project["id"])
    bot = db.put("agents", status="running", chat_id=chat["id"])
    try:
        yield Computer(db, Backups(db)), chat, bot, root
    finally:
        db.conn.close()


def test_environment(monkeypatch):
    monkeypatch.setenv("SWARMDESK_INITIAL_KEY", "sample QA data")
    monkeypatch.setenv("LLAMA_API_KEY", "sample QA data")
    monkeypatch.setenv("OPENAI_API_KEY", "sample QA data")
    assert not any("sample QA data" in value for value in environment().values())


@pytest.mark.asyncio
async def test_child_approval_and_cancellation(computer):
    machine, chat, bot, _ = computer
    task = asyncio.create_task(machine.ask(chat, bot, "terminal", "test"))
    await asyncio.sleep(0)
    assert bot["status"] == "waiting"
    pending, = machine.db.where("approvals")
    assert pending["agent_id"] == bot["id"]
    assert pending["chat_id"] == chat["id"]
    machine.reply(pending["id"], False)
    assert not await task
    assert not machine.db.where("approvals")
    assert bot["status"] == "running"
    other = asyncio.create_task(machine.ask(chat, bot, "terminal", "test"))
    await asyncio.sleep(0)
    other.cancel()
    await asyncio.gather(other, return_exceptions=True)
    assert not machine.db.where("approvals")
    assert not machine.requests


@pytest.mark.asyncio
async def test_terminal_immediate_stop(computer):
    machine, chat, _, root = computer
    job = await machine.terminal(chat, "echo test")
    result = await machine.term_control("terminal.stop", job)
    assert result["status"] == "paused" and result["code"] is not None
    assert not result["pending"] and not machine.db.where("approvals")


@pytest.mark.asyncio
async def test_terminal_approval_output_and_rollback(computer):
    machine, chat, _, root = computer
    target = root / "test.txt"
    target.write_text("before")
    try:
        job = await machine.terminal(chat, '''python -u -c "print('READY'); open('test.txt','w').write(input())"''')
        assert job["pending"]
        await asyncio.sleep(0)
        request, = machine.db.where("approvals")
        assert target.read_text() == "before"
        machine.reply(request["id"], True)
        task, _ = machine.tasks[job["id"]]
        async with asyncio.timeout(10):
            while True:
                info = await machine.term_control("terminal.read", job)
                if info["code"] is not None or "READY" in info["text"]:
                    break
                await asyncio.sleep(.1)
        assert "READY" in info["text"]
        await machine.term_control("terminal.input", {"id": job["id"], "text": "approved\n"})
        await asyncio.wait_for(task, timeout=10)
        info = await machine.term_control("terminal.read", job)
        assert info["code"] == 0 and target.read_text() == "approved"
        backup, = machine.db.where("backups")
        await machine.backups.restore(backup["id"])
        assert target.read_text() == "before"
    finally:
        await machine.stop()
