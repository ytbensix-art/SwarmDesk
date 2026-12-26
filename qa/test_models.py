"""Profile and node validation, plus optional real local model runs."""
import json
import os
import secrets
import time
from pathlib import Path

import pytest

from conftest import eventually


def test_profile_and_node_validation(client, tmp_path):
    invalid = tmp_path / "truncated.gguf"
    invalid.write_bytes(b"GGUF")
    assert client.http.post("/api/models/scan", json={"path": str(invalid)}).status_code == 400
    assert client.http.post("/api/profiles", json={"path": str(invalid)}).status_code == 400
    # Input validation only. No attempt to connect to another machine.
    assert client.http.post("/api/nodes", json={"host": "127.0.0.1", "port": -5}).status_code == 400
    assert client.http.post("/api/nodes", json={"host": "127.0.0.1", "device": "invalid"}).status_code == 400


def test_model_scan_and_profile_crud(client):
    data = client.http.get("/api/inference").raise_for_status().json()
    if not data["profiles"]:
        pytest.skip("No local model profile")
    source = data["profiles"][0]
    path = Path(source["path"])
    assert path.is_file()
    scan = client.http.post("/api/models/scan", json={"path": str(path)}).raise_for_status().json()
    model = next(m for m in scan if Path(m["path"]) == path)
    assert model["size_mib"] > 0 and model["architecture"] and model["layers"] > 0
    request = dict(path=str(path), name="QA model", ctx=8192, parallel=1, gpu_layers=0,
                   reasoning="off", idle_sec=60, load_mode="mmap", lazy_mode="on")
    created = client.http.post("/api/profiles", json=request).raise_for_status().json()
    assert request.items() <= created.items()
    pid = created["id"]
    assert pid != source["id"]
    change = {"id": pid, "name": "Updated", "kv": "q8_0", "threads": 2}
    result = client.http.post("/api/profiles", json=change).raise_for_status().json()
    assert change.items() <= result.items()
    for invalid in ({"parallel": 0}, {"load_mode": "dio"}, {"rpc": ["unknown"]}):
        response = client.http.post("/api/profiles", json={"id": pid, **invalid})
        assert response.status_code == 400
    assert client.get("profiles", pid) == result
    assert client.http.delete(f"/api/profiles/{pid}").is_success
    assert not any(row["id"] == pid for row in client.state()["profiles"])
    assert path.is_file()


real_model = pytest.mark.skipif(os.environ.get("QA_MODEL") != "1", reason="Opt in to loading local GGUF")


def chat_result(client, cid, seconds=180):
    def done():
        state = client.state()
        chat = next(item for item in state["chats"] if item["id"] == cid)
        messages = [item for item in state["messages"] if item["chat_id"] == cid]
        approvals = [a for a in state["approvals"] if a["chat_id"] == cid]
        if approvals:
            pytest.fail("Unexpected approval required for a no-tools question")
        if chat["status"] in ("blocked", "error"):
            pytest.fail(f"Chat status {chat['status']}, final message {messages[-1]['text'][-350:]}")
        if chat["status"] == "done":
            return messages
    return eventually(done, seconds=seconds, step=.4)


@real_model
def test_real_opencode_answer_and_followup(client, project):
    pid, root = project
    state = client.state()
    assert state["engine"]["available"] and state["engine"]["version"]
    cid = client.chat(pid, mode="chat", reasoning="off")
    client.act("send", chat_id=cid, text="Answer only with the number. What is 8 plus 11? No tools.")
    messages = chat_result(client, cid)
    answers = [m["text"] for m in messages if m["role"] == "assistant"]
    assert answers and "19" in answers[-1]
    client.act("send", chat_id=cid, text="Multiply your last result by three. Number only. No tools.")
    messages = chat_result(client, cid)
    answers = [m["text"] for m in messages if m["role"] == "assistant"]
    assert len(answers) >= 2 and "57" in answers[-1]
    assert not any(item["role"] == "tool" for item in messages)
    assert client.state()["inference"]["running"]


def approval(client, cid):
    def find():
        state = client.state()
        for request in state["approvals"]:
            if request["chat_id"] == cid:
                return request
        chat = next(c for c in state["chats"] if c["id"] == cid)
        if chat["status"] in ("blocked", "error", "done"):
            msgs = [m for m in state["messages"] if m["chat_id"] == cid]
            pytest.fail(f"Expected approval. Got {chat['status']}: {msgs[-1]['text'][:250]}")
    return eventually(find, seconds=120, step=.3)


@real_model
def test_real_child_shell_permission(client, project):
    pid, root = project
    marker = "CALC" + secrets.token_hex(3)
    probe = root / "qa_probe.py"
    fixture = "print('" + marker + "')\n"
    probe.write_text(fixture, encoding="utf-8")
    cid = client.chat(pid, mode="agent", reasoning="off")
    prompt = ("Use the shell tool once to run exactly: python qa_probe.py\n"
              "Reply with its output. No other tools. Do not open any files.")
    child = client.act("agent.add", chat_id=cid, name="QA worker", role="Tester",
                       task=prompt, model="")["id"]
    request = approval(client, cid)
    assert request["agent_id"] == child and request["action"] == "shell"
    info = json.loads(request["detail"])
    # Never auto-approve model-chosen shell commands. Match this single local fixture.
    assert info["resources"] == ["python qa_probe.py"]
    assert probe.read_text(encoding="utf-8") == fixture
    client.act("approve", id=request["id"], allow=True)
    messages = chat_result(client, cid)
    assert any(m["role"] == "tool" and marker in m["text"] for m in messages)
    assert any(m["role"] == "assistant" and marker in m["text"] for m in messages)
    assert any(r["from_id"] == child and r["kind"] == "result" for r in client.state()["communications"])


@real_model
def test_real_external_read(client, project):
    pid, root = project
    external = root.parent / "qa_public" / "sample.txt"
    external.parent.mkdir()
    marker = "EXTERNAL" + secrets.token_hex(3)
    external.write_text(marker, encoding="utf-8")
    cid = client.chat(pid, mode="agent", reasoning="off")
    client.act("send", chat_id=cid, text=f"Use only the read tool on {external.as_posix()}. "
               "Respond only with that file's contents. No shell and no other tools.")
    request = approval(client, cid)
    assert request["action"] == "external_directory"
    info = json.loads(request["detail"])
    for target in info["resources"]:
        folder = str(target).replace("\\", "/").rstrip("*/")
        assert Path(folder) in (external, external.parent)
    assert info["resources"]
    client.act("approve", id=request["id"], allow=True)
    messages = chat_result(client, cid)
    assert any(m["role"] == "tool" and marker in m["text"] for m in messages)
    assert any(m["role"] == "assistant" and marker in m["text"] for m in messages)


@real_model
def test_real_mcp_memory(client, project, settings):
    pid, root = project
    client.act("settings", memory=True)
    cid = client.chat(pid, mode="agent", reasoning="off")
    client.act("send", chat_id=cid, text="Call desk_remember once with text 'Test data ALPHA-72'. "
               "No other tools. Confirm after the call.")
    messages = chat_result(client, cid)
    assert any(m["role"] == "tool" and m["tool"] == "desk_remember" for m in messages)
    assert any(m["project_id"] == pid and "ALPHA-72" in m["text"] for m in client.state()["memory"])


@real_model
def test_real_stream_pause_resume(client, project):
    pid, root = project
    cid = client.chat(pid, mode="chat", reasoning="off")
    client.act("send", chat_id=cid, text="List the integers from 1 through 175 in order. "
               "Finish with the word READY. Do not use any tools.")
    def streaming():
        state = client.state()
        return next((m for m in state["messages"] if m["chat_id"] == cid and
                     m["role"] == "assistant" and m["status"] == "running" and len(m["text"]) >= 20), None)
    partial = eventually(streaming, seconds=60, step=.08)
    client.act("pause", chat_id=cid)
    assert client.get("chats", cid)["status"] == "paused"
    stopped = client.get("messages", partial["id"])
    assert stopped["status"] == "paused"
    time.sleep(.6)
    assert client.get("messages", partial["id"])["text"] == stopped["text"]
    client.act("resume", chat_id=cid)
    messages = chat_result(client, cid, seconds=240)
    answers = [m for m in messages if m["role"] == "assistant" and m["status"] == "done"]
    assert answers and "175" in answers[-1]["text"] and "READY" in answers[-1]["text"]
