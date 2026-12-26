"""Regression for repeated tool actions within one OpenCode turn."""

from types import SimpleNamespace

import pytest

from swarm.opencode import RepeatedTool, Turn, rules
from swarm.storage import Store


def message(i, command="python -m unittest test_sum", text="Ran 1 test. OK"):
    return dict(
        type="assistant",
        content=[
            dict(
                type="tool",
                id=str(i),
                name="shell",
                state=dict(
                    input=dict(command=command),
                    status="completed",
                    content=[dict(text=text)],
                    metadata=dict(exit=0),
                ),
            )
        ],
    )


def test_duplicate_events_and_real_repetition(tmp_path):
    db = Store(tmp_path / "home")
    agent = db.put("agents", tools=[], files=[], tests=[])
    try:
        turn = Turn(SimpleNamespace(db=db), {"id": "chat"}, agent, None, tmp_path, "review")
        for _ in range(10):
            turn.ingest(message(1))
        assert turn.repeats == 1
        turn.ingest(message(2, text="2 tests. OK"))
        assert turn.repeats == 1
        turn.ingest(message(3, command="python -m unittest other"))
        turn.ingest(message(4))
        turn.ingest(message(5))
        with pytest.raises(RepeatedTool):
            turn.ingest(message(6))
        assert len(agent["tests"]) == len(turn.exits) == 6
    finally:
        db.conn.close()


@pytest.mark.parametrize("access", ["full", "restricted"])
def test_review_followup_cannot_run_more_commands(access):
    decisions = {r["action"]: r["effect"] for r in rules(access, "audit_summary")}
    assert decisions["*"] == "deny"
    assert decisions["read"] == "allow"
    for key in ("shell", "edit", "desk_*"):
        assert decisions.get(key, decisions["*"]) == "deny"
    assert rules(access, "planner") == [{"action": "*", "resource": "*", "effect": "deny"}]
