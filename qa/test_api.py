"""Exercise actual HTTP endpoints, SQLite persistence and filesystem effects."""
import json
import subprocess
import time

from conftest import Sandbox


def test_auth_and_devices(service, client):
    with service.client(login=False) as mobile, service.client(login=False) as laptop:
        assert mobile.http.get("/api/state").status_code == 401
        assert mobile.http.get("/api/events").status_code == 401
        assert mobile.post("memory.clear").status_code == 401
        assert mobile.http.post("/api/login", json={"key": "invalid", "name": "guest"}).status_code in (401, 403)
        issued = client.act("key.create", name="iPhone QA")
        response = mobile.login(issued["key"], "iPhone QA")
        assert "httponly" in response.headers["set-cookie"].lower()
        assert "samesite" in response.headers["set-cookie"].lower()
        assert mobile.id == mobile.state()["me"]
        assert mobile.id != client.id
        assert client.get("devices", mobile.id)["key_id"] == issued["id"]
        serialized = json.dumps(client.state())
        assert issued["key"] not in serialized
        assert service.key not in serialized
        laptop.login(issued["key"], "Laptop QA")
        client.act("device.revoke", id=mobile.id)
        assert mobile.http.get("/api/state").status_code == 401
        assert laptop.state()["me"] == laptop.id
        client.act("key.revoke", id=issued["id"])
        assert laptop.http.get("/api/state").status_code == 401
        assert mobile.http.post("/api/login", json={"key": issued["key"], "name": "iPhone"}).status_code in (401, 403)
    assert client.http.post("/api/logout", json={}).is_success
    assert client.http.get("/api/state").status_code == 401


def test_json_content_type(client):
    result = client.http.post("/api/action", content=b'{"op":"memory.clear"}',
                              headers={"Content-Type": "text/plain"})
    assert 400 <= result.status_code < 500


def test_capability_and_origin_boundaries(service, client):
    with service.client(login=False) as guest:
        for route in ("state", "inference", "screens/missing"):
            assert guest.http.get(f"/api/{route}").status_code == 401
        for route in ("action", "models/scan", "profiles", "nodes"):
            assert guest.http.post(f"/api/{route}", json={}).status_code == 401
    assert client.http.get("/api/state", headers={"Host": "example.invalid"}).status_code == 403
    payload = {"op": "memory.save", "kind": "note", "text": "Should not be stored"}
    response = client.http.post("/api/action", json=payload,
                                headers={"Origin": "https://example.invalid"})
    assert response.status_code == 403
    assert not any(m["text"] == payload["text"] for m in client.state()["memory"])
    authenticated = client.http.get("/api/state")
    assert authenticated.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in authenticated.headers["content-security-policy"]
    assert "_hash" not in authenticated.text


def test_projects_keep_app_data_outside_workspaces(service, client):
    for folder in (service.home, service.home / "inference", service.root):
        result = client.post("project.add", path=str(folder))
        assert 400 <= result.status_code < 500


def test_tls_and_live_events(tmp_path, monkeypatch):
    from swarm import __main__
    monkeypatch.setattr(__main__, "HOME", tmp_path)
    tls = __main__.certificate("127.0.0.1")
    sandbox = Sandbox(tmp_path)
    try:
        sandbox.start(tls=tls)
        with sandbox.client(login=False) as observer, sandbox.client("Controller") as client:
            response = observer.login(sandbox.key, "Observer")
            assert "secure" in response.headers["set-cookie"].lower()
            assert observer.state()["me"] == observer.id
            with observer.http.stream("GET", "/api/events", timeout=6) as stream:
                assert stream.headers["content-type"].startswith("text/event-stream")
                client.act("memory.save", kind="note", text="Notify observers")
                lines = stream.iter_lines()
                assert next(lines) == "event: change"
                assert next(lines).startswith("data: ")
            assert observer.state()["memory"][-1]["text"] == "Notify observers"
    finally:
        sandbox.stop()


def test_state_metrics_and_settings(client, settings):
    state = client.state()
    for collection in ("projects", "chats", "agents", "messages", "communications",
                       "approvals", "memory", "backups", "schedules", "desktop",
                       "extensions", "profiles", "nodes", "devices", "keys"):
        assert isinstance(state[collection], list), collection
    metrics = state["metrics"]
    for key in ("cpu", "ram", "gpu", "vram"):
        assert metrics[key] is None or 0 <= metrics[key] <= 100
    for key in ("ram_total", "ram_free", "disk_read", "disk_write",
                "net_in", "net_out", "queue", "active"):
        assert metrics[key] >= 0
    assert metrics["ram_total"] >= metrics["ram_free"] > 0
    assert {"available", "version"} <= state["engine"].keys()
    changes = {"parallel": 3, "depth": 3, "children": 2, "auto_model": True}
    client.act("settings", **changes)
    assert changes.items() <= client.state()["settings"].items()


def test_project_and_chat_lifecycle(client, tmp_path):
    path = tmp_path / "Создано через API"
    pid = client.act("project.add", path=str(path), create=True, name="Workspace QA")["id"]
    assert path.is_dir()
    (path / "keep.txt").write_text("retained")
    assert client.get("projects", pid)["name"] == "Workspace QA"
    cid = client.chat(pid, mode="plan", reasoning="high", criteria="Выполнить тест", goal=True)
    row = client.get("chats", cid)
    assert row["mode"] == "plan" and row["reasoning"] == "high" and row["goal"]
    assert row["access"] == "restricted" and row["criteria"] == "Выполнить тест"
    client.act("chat.update", id=cid, title="Проверено", mode="agent", access="full")
    row = client.get("chats", cid)
    assert row["title"] == "Проверено" and row["mode"] == "agent" and row["access"] == "full"
    client.act("chat.delete", id=cid)
    assert not any(c["id"] == cid for c in client.state()["chats"])
    client.act("project.remove", id=pid)
    assert not any(p["id"] == pid for p in client.state()["projects"])
    assert (path / "keep.txt").read_text() == "retained"


def test_reopen_recovers_archived_notes_and_backups(client, project):
    pid, root = project
    file = root / "archived.txt"
    file.write_text("initial")
    backup_id = client.act("backup.create", project_id=pid)["id"]
    note_id = client.act("memory.save", project_id=pid, text="archive test")["id"]
    client.act("project.remove", id=pid)
    state = client.state()
    assert not any(item["id"] == backup_id for item in state["backups"])
    assert not any(item["id"] == note_id for item in state["memory"])
    file.write_text("changed")
    reopened = client.act("project.add", path=str(root))["id"]
    assert reopened == pid
    assert client.get("memory", note_id)["project_id"] == reopened
    assert client.get("backups", backup_id)["project_id"] == reopened
    client.act("backup.restore", id=backup_id)
    assert file.read_text() == "initial"


def test_files_and_diff(client, project):
    pid, root = project
    folder = root / "src"
    folder.mkdir()
    f = folder / "файл.txt"
    f.write_text("before\n", encoding="utf-8")

    def git(*args):
        subprocess.run(["git", "-c", "core.hooksPath=NUL", "-c", "user.name=QA",
                        "-c", "user.email=qa@example.invalid", "-c", "commit.gpgSign=false",
                        *args], cwd=root, capture_output=True, check=True)
    git("init")
    git("add", "-f", "src")
    git("commit", "-m", "Baseline")
    f.write_text("after\n", encoding="utf-8")
    assert any(x["name"] == "src" and x["dir"] for x in client.act("files", project_id=pid)["items"])
    files = client.act("files", project_id=pid, path="src")["items"]
    child = next(i for i in files if i["name"] == f.name)
    assert child["size"] == len(f.read_bytes()) and not child["dir"]
    assert client.act("files", project_id=pid, path=child["path"])["text"].strip() == "after"
    diff = client.act("diff", project_id=pid)["text"]
    assert "-before" in diff and "+after" in diff
    (root.parent / "outside.txt").write_text("outside test project")
    denied = client.post("files", project_id=pid, path="../outside.txt")
    assert 400 <= denied.status_code < 500


def test_memory_crud(client, project, settings):
    pid, root = project
    client.act("settings", memory=True)
    client.act("memory.save", project_id=pid, kind="note", text="Тестовое решение")
    client.act("memory.save", kind="note", text="Global QA")
    local = next(i for i in client.state()["memory"] if i["project_id"] == pid)
    assert local["text"] == "Тестовое решение"
    client.act("memory.save", id=local["id"], project_id=pid, kind="note", text="Edited")
    assert client.get("memory", local["id"])["text"] == "Edited"
    client.act("settings", memory=False)
    assert client.state()["settings"]["memory"] is False
    client.act("settings", memory=True)
    assert client.get("memory", local["id"])["text"] == "Edited"
    client.act("memory.delete", id=local["id"])
    assert not any(i["id"] == local["id"] for i in client.state()["memory"])
    assert any(i["text"] == "Global QA" for i in client.state()["memory"])
    client.act("memory.clear")
    assert not client.state()["memory"]


def test_backup_rotation_restore(client, project, settings):
    pid, root = project
    client.act("settings", backups=True, before=False, max_count=2)
    folder = root / "Проект"
    folder.mkdir()
    text = folder / "имя.txt"
    binary = root / "blob.bin"
    binary.write_bytes(bytes(range(256)))
    def snapshots():
        return sorted([i for i in client.state()["backups"] if i["project_id"] == pid],
                      key=lambda i: i["created"])
    for value in ("one", "two", "three"):
        text.write_text(value, encoding="utf-8")
        client.act("backup.create", project_id=pid)
        assert snapshots()[-1]["size"] > 0
        if value == "one":
            first_id = snapshots()[-1]["id"]
        if value == "two":
            second_id = snapshots()[-1]["id"]
        time.sleep(.08)
    assert len(snapshots()) == 2 and first_id not in [i["id"] for i in snapshots()]
    text.write_text("changed")
    binary.unlink()
    client.act("backup.restore", id=second_id)
    assert text.read_text(encoding="utf-8") == "two"
    assert binary.read_bytes() == bytes(range(256))
    # The pre-restore checkpoint itself counts towards rotation.
    assert len(snapshots()) == 2
    rollback = next(i for i in snapshots() if i["reason"] == "restore")
    client.act("backup.delete", id=rollback["id"])
    assert rollback["id"] not in [i["id"] for i in snapshots()]


def test_extension_registry(client, project):
    _, root = project
    path = root / "SKILL.md"
    path.write_text("---\nname: qa\ndescription: Local acceptance check\n---\nQA only.")
    client.act("extension.add", kind="skill", name="QA skill", path=str(path))
    item = next(e for e in client.state()["extensions"] if e["path"] == str(path))
    for value in (False, True):
        client.act("extension.toggle", id=item["id"], enabled=value)
        assert client.get("extensions", item["id"])["enabled"] is value
    client.act("extension.delete", id=item["id"])
    assert not any(e["id"] == item["id"] for e in client.state()["extensions"])
    assert path.is_file()


def test_schedule_crud(client, project):
    pid, root = project
    schedule = dict(name="Only in QA", project_id=pid, text="Summarize local changes", mode="plan",
                    model="", reasoning="default", access="restricted", criteria="", goal=False,
                    at=time.time() + 3600, interval=0, condition="exists:ready.txt", enabled=True)
    client.act("schedule.save", **schedule)
    item = next(s for s in client.state()["schedules"] if s["project_id"] == pid)
    for key in ("name", "text", "condition", "access", "mode", "enabled"):
        assert item[key] == schedule[key], key
    schedule.update(interval=7200, enabled=False, condition="git:dirty")
    client.act("schedule.save", id=item["id"], **schedule)
    updated = client.get("schedules", item["id"])
    assert not updated["enabled"] and updated["interval"] == 7200 and updated["condition"] == "git:dirty"
    client.act("schedule.delete", id=item["id"])
    assert not any(s["id"] == item["id"] for s in client.state()["schedules"])


def test_persistence_after_restart(tmp_path):
    sandbox = Sandbox(tmp_path)
    workspace = tmp_path / "test"
    try:
        sandbox.start()
        with sandbox.client() as client:
            pid = client.act("project.add", path=str(workspace), name="Restart", create=True)["id"]
            cid = client.chat(pid, title="Survives stop")
            client.act("memory.save", project_id=pid, kind="note", text="Restart QA")
            client.act("settings", depth=3)
        sandbox.stop()
        sandbox.start()
        with sandbox.client() as client:
            assert client.get("projects", pid)["name"] == "Restart"
            assert client.get("chats", cid)["title"] == "Survives stop"
            assert any(m["text"] == "Restart QA" for m in client.state()["memory"])
            assert client.state()["settings"]["depth"] == 3
    finally:
        sandbox.stop()
