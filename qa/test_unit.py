"""No server, browser, model load or external requests."""
import json

import pytest

from swarm.inference import Profile, gguf, signature
from swarm.storage import Store, now
from swarm.team import review_problem


def test_store_recovery(tmp_path):
    db = Store(tmp_path)
    try:
        p = db.put("projects", path=str(tmp_path), name="Проект")
        c = db.put("chats", project_id=p["id"], status="running")
        a = db.put("agents", chat_id=c["id"], status="waiting")
        db.msg(c, "tool", "Project test", a, status="running")
        db.put("runs", status="queued", chat_id=c["id"])
        db.put("approvals", chat_id=c["id"])
        db.save_settings({"depth": 3, "parallel": 5, "unknown": "ignored"})
        key = db.key("QA key")
        valid = db.put("devices", key_id=key["id"], last=now())
        db.put("devices", key_id=key["id"], last=now() - 31*86400)
        db.put("devices", key_id="invalid", last=now())
    finally:
        db.conn.close()
    db = Store(tmp_path)
    try:
        db.recover()
        for kind in ("chats", "agents", "messages", "runs"):
            assert [row["status"] for row in db.where(kind)] == ["paused"]
        assert not db.where("approvals")
        assert db.where("devices") == [valid]
        assert db.settings["depth"] == 3 and db.settings["parallel"] == 5
        assert "unknown" not in db.settings
        assert db.project(c)["name"] == "Проект"
        assert db.path(c) == tmp_path
    finally:
        db.conn.close()


def test_store_key_and_device_privacy(tmp_path):
    db = Store(tmp_path)
    try:
        with pytest.raises(ValueError):
            db.key("weak", raw="short")
        key = db.key("host")
        second = db.key("second")
        db.put("devices", key_id=second["id"], _token="private")
        db.put("secrets", text="test secret")
        serialized = json.dumps(db.public())
        for value in (key["key"], second["key"], "_hash", "_token", "private", "test secret"):
            assert value not in serialized
        db.revoke(second["id"])
        assert not db.where("devices")
        with pytest.raises(ValueError):
            db.revoke(key["id"])
    finally:
        db.conn.close()


def test_settings_reject_invalid_types_as_unit(tmp_path):
    db = Store(tmp_path)
    try:
        initial = dict(db.settings)
        for changes in ({"parallel": 0}, {"depth": -1}, {"children": False},
                        {"memory": 1}, {"parallel": 4, "max_bytes": -1}):
            with pytest.raises(ValueError):
                db.save_settings(changes)
            assert initial == db.settings
    finally:
        db.conn.close()


def test_model_profile_identity():
    base = Profile(path="qa.gguf").model_dump()
    cosmetic = dict(base, id="qa", name="Test", idle_sec=123)
    assert signature(base) == signature(cosmetic)
    for change in ({"ctx": 8192}, {"parallel": 4}, {"reasoning": "on"},
                   {"gpu_layers": 4}, {"rpc": ["n"]}, {"kv": "q8_0"}):
        assert signature(base) != signature(dict(base, **change))
    for change in ({"ctx": 0}, {"parallel": 0}, {"reasoning": "wrong"},
                   {"kv": "wrong"}, {"temperature": float("nan")}):
        with pytest.raises(ValueError):
            Profile(path="qa.gguf", **change)


def test_gguf_reject_missing_or_invalid(tmp_path):
    path = tmp_path / "model.gguf"
    with pytest.raises(ValueError):
        gguf(path)
    path.write_bytes(b"plain data")
    with pytest.raises(ValueError):
        gguf(path)


def test_review_requires_evidence_and_resolved_test_results():
    review = {"result": "VERDICT: PASS"}
    assert review_problem("inspect the file", review)
    review["_evidence"] = ["read"]
    assert not review_problem("inspect the file", review)
    assert review_problem("run pytest", review)
    review["_evidence"].append("shell")
    review["_exits"] = [{"command": "pytest", "code": 1}]
    assert review_problem("run pytest", review)
    review["_exits"].append({"command": "pytest", "code": 0})
    assert not review_problem("run pytest", review)
    review["result"] = "VERDICT: PASS\nunverified"
    assert review_problem("run pytest", review)
    review["result"] = "VERDICT: FAIL\nVERDICT: PASS"
    assert review_problem("run pytest", review)
