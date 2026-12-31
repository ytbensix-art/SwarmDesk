import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from conftest import eventually
from swarm.computer import inspect_project
from swarm.opencode import rules


def test_auto_terminal(client, project):
    pid, root = project
    cid = client.chat(pid, mode="agent", access="auto")
    (root / "src").mkdir()
    (root / "src" / "main.py").touch()
    (root / "src" / ".env").touch()
    (root / "src" / "credentials.json").touch()
    job = client.act("terminal", chat_id=cid, command="ls src")
    assert job["text"] == "main.py" and not job["pending"]
    for command in ("pwd > marker", "ls ..", "dir .env", "unknown", "ls; pwd"):
        job = client.act("terminal", chat_id=cid, command=command)
        assert job["pending"]
        approval = eventually(
            lambda: next((a for a in client.state()["approvals"] if a["chat_id"] == cid), None)
        )
        assert approval["detail"] == f"{root}\n{command}"
        client.act("approve", id=approval["id"], allow=False)
        assert client.wait_command(job["id"])["status"] == "denied"
        assert client.post("approve", id=approval["id"], allow=True).status_code == 400
    assert not (root / "marker").exists()


@pytest.mark.parametrize(
    "command",
    [
        "ls ../",
        "ls /",
        "ls .git",
        "ls -al",
        "ls  src",
        "ls src/..",
        "ls \\server",
        "pwd && dir",
        "pwd | tee file",
        "pwd\nls",
        "ls $(pwd)",
        "cat .env",
        "sudo ls",
        "Remove-Item file",
        "curl example.org",
        "npm install",
        "python -V",
        "git status",
    ],
)
def test_ambiguous_requires_confirmation(tmp_path, command):
    assert inspect_project(tmp_path, command) is None


def test_no_link_traversal(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    try:
        (root / "docs").symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        import subprocess

        subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "docs"), str(tmp_path)], check=True)
    assert inspect_project(root, "ls docs") is None


def test_agent_policy():
    policy = {r["action"]: r["effect"] for r in rules("auto", "agent")}
    for tool in ("*", "shell", "edit", "read", "webfetch", "websearch", "external_directory"):
        assert policy[tool] == "ask"
    assert rules("auto", "chat") == rules("restricted", "chat")


@pytest.mark.asyncio
async def test_auto_agent_bridge(tmp_path):
    from swarm.opencode import Turn
    from swarm.service import Service
    from swarm.storage import Store
    from swarm.team import Team

    service = Service(Store(tmp_path / "home"))
    team = service.team = Team(service)
    root = tmp_path / "workspace"
    project = await service.action(dict(op="project.add", path=str(root), create=True))
    chat = service.chat(dict(project_id=project["id"], mode="ultra", access="auto"))
    agent = team.create(chat, team.root(chat), name="Child")
    turn = Turn(team, chat, agent, None, root, "agent")
    server = await asyncio.start_server(turn.handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    env = dict(os.environ, DESK_PORT=str(port), DESK_ACCESS="auto", DESK_BRIDGE=turn.key)
    bridge = Path(__file__).resolve().parents[1] / "swarm" / "bridge.py"
    try:
        async with server:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                str(bridge),
                env=env,
                stdin=-1,
                stdout=-1,
            )
            calls = [
                dict(
                    id=i, method="tools/call", params=dict(name="inspect", arguments=dict(command=cmd))
                )
                for i, cmd in enumerate(["pwd", "ls ..", "pwd > marker"])
            ]
            payload = "".join(json.dumps(c) + "\n" for c in calls)
            output, _ = await asyncio.wait_for(proc.communicate(payload.encode()), 10)
            answers = [json.loads(line)["result"] for line in output.splitlines()]
            assert [r["isError"] for r in answers] == [False, True, True]
            assert json.loads(answers[0]["content"][0]["text"])["output"] == str(root)
            assert not (root / "marker").exists()
            assert len(service.db.where("desktop", action="inspect")) == 1
    finally:
        await service.inf.close()
        service.db.conn.close()
