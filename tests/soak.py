"""Real Playwright disconnect and autonomous scheduling acceptance. Only throwaway files."""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "qa"))
from conftest import Sandbox, eventually
from playwright.sync_api import sync_playwright


def run(folder, seconds):
    workspace = folder / "working"
    workspace.mkdir()
    (workspace / "monitor.py").write_text(
        """
import json, pathlib, time, sqlite3
p=pathlib.Path("roundtrip.sqlite3")
db=sqlite3.connect(p)
db.execute("create table if not exists data(i integer primary key, v text)")
t=time.monotonic()
i=0
while time.monotonic()-t<%s:
    i+=1
    item=json.dumps([i, i**2, "Привет"])
    db.execute("insert or replace into data values (?,?)",(i,item))
    db.commit()
    assert db.execute("select v from data where i=?",(i,)).fetchone()[0]==item
    time.sleep(.5)
assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
print("ROUNDTRIP_OK",i)
"""
        % int(seconds),
        encoding="utf8",
    )
    sandbox = Sandbox(folder)
    sandbox.start()
    try:
        with sandbox.client() as api, sync_playwright() as pw:
            pid = api.act("project.add", path=str(workspace), name="Проверка SQLite")["id"]
            cid = api.chat(pid, mode="agent", reasoning="off", title="Проверка записи и чтения")
            browser = pw.webkit.launch(headless=True)
            page = browser.new_page(**pw.devices["iPhone 15"])
            page.goto(sandbox.url + "/#key=" + sandbox.key)
            page.locator(".shell").wait_for()
            page.evaluate("(id)=>{ localStorage.currentChat=id }", cid)
            page.reload()
            page.locator(".compose textarea").fill(
                "Use the shell once. Run exactly python monitor.py in the current directory. Wait for completion. Report the exact output. No other commands, tools or edits."
            )
            page.locator(".compose button.send").click()

            def requested():
                return next((x for x in api.state()["approvals"] if x["chat_id"] == cid), None)

            q = eventually(requested, seconds=100)
            assert q["action"] == "shell" and json.loads(q["detail"])["resources"] == [
                "python monitor.py"
            ]
            prompt = "Return only the number 681. Do not use any tool."
            sid = api.act(
                "schedule.save",
                name="Heartbeat",
                project_id=pid,
                mode="chat",
                reasoning="off",
                at=time.time() + 3,
                text=prompt,
                interval=27,
                condition="",
                enabled=True,
            )["id"]
            page.get_by_role("button", name="Разрешить", exact=True).click()
            eventually(lambda: not requested())
            browser.close()
            disconnected = time.monotonic()
            print("Browser closed, scheduled checks enabled", flush=True)
            # No tabs, API clients or polling during the main part of the run.
            api.close()
            time.sleep(seconds)
            with sandbox.client() as observer:

                def ended():
                    state = observer.state()
                    return (
                        state
                        if next(c["status"] for c in state["chats"] if c["id"] == cid)
                        in ("blocked", "error", "done")
                        else None
                    )

                state = eventually(ended, seconds=90)
                observer.act("schedule.save", id=sid, enabled=False)
                messages = [x["text"] for x in state["messages"] if x["chat_id"] == cid]
                checks = [c for c in state["chats"] if c["id"] != cid and c["status"] == "done"]
                print(
                    "Seconds without browser",
                    round(time.monotonic() - disconnected, 1),
                    "finished checks",
                    len(checks),
                    "agents",
                    len(state["agents"]),
                    flush=True,
                )
                print("Final", messages[-1][:300])
                assert len(checks) >= max(1, seconds // 27 - 1)
                assert all(
                    any(
                        m["chat_id"] == c["id"] and m["role"] == "assistant" and "681" in m["text"]
                        for m in state["messages"]
                    )
                    for c in checks
                )
                assert "ROUNDTRIP_OK" in messages[-1]
                assert len(state["inference"]["running"]) == 1
                print(
                    "Successful commands and scheduled checks share a single llama-server", flush=True
                )
            subprocess.run(
                [sys.executable, "-m", "swarm", "--stop"],
                cwd=ROOT,
                env=dict(os.environ, SWARMDESK_HOME=str(sandbox.home)),
                check=True,
            )
            assert sandbox.process.wait(30) == 0
    finally:
        sandbox.stop()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="swarmdesk-soak-") as root:
        run(Path(root), int(sys.argv[1]) if len(sys.argv) > 1 else 180)
