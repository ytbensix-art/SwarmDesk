"""Terminal and desktop approval tests using only disposable projects."""
import os
import sys
import time

import pytest

from conftest import eventually


def waiting_for(client, chat_id):
    def lookup():
        return next((a for a in client.state()["approvals"] if a["chat_id"] == chat_id), None)
    return eventually(lookup)


def test_restricted_terminal(client, project, settings):
    pid, root = project
    client.act("settings", backups=True, before=True)
    (root / "keep.txt").write_text("before")
    chat_id = client.chat(pid)
    command = '''python -c "from pathlib import Path; Path('keep.txt').write_text('approved'); print('OK')"'''
    for permission in (False, True):
        result = client.act("terminal", chat_id=chat_id, command=command)
        assert result["pending"] and result["id"]
        request = waiting_for(client, chat_id)
        assert "keep.txt" in request["detail"]
        assert (root / "keep.txt").read_text() == "before"
        client.act("approve", id=request["id"], allow=permission)
        assert not any(a["id"] == request["id"] for a in client.state()["approvals"])
        if not permission:
            time.sleep(.5)
            assert (root / "keep.txt").read_text() == "before"
        else:
            output = client.wait_command(result["id"])
            assert output["code"] == 0 and "OK" in output["text"]
            assert (root / "keep.txt").read_text() == "approved"
            assert any(b["project_id"] == pid for b in client.state()["backups"])


def test_full_terminal_stdin_and_exit(client, project):
    pid, root = project
    chat_id = client.chat(pid, access="full")
    result = client.act("terminal", chat_id=chat_id,
                        command='''python -u -c "print('READY'); print(input().upper()); exit(7)"''')
    assert not result.get("pending")
    eventually(lambda: "READY" in client.act("terminal.read", id=result["id"])["text"])
    client.act("terminal.input", id=result["id"], text="interactive\n")
    output = client.wait_command(result["id"])
    assert output["code"] == 7
    assert "INTERACTIVE" in output["text"]
    assert not any(a["chat_id"] == chat_id for a in client.state()["approvals"])


def test_terminal_stop(client, project):
    pid, root = project
    chat_id = client.chat(pid, access="full")
    command = '''python -u -c "import time; print('READY'); time.sleep(4); print('late'); open('late.txt', 'w').close()"'''
    job = client.act("terminal", chat_id=chat_id, command=command)["id"]
    eventually(lambda: "READY" in client.act("terminal.read", id=job)["text"])
    client.act("terminal.stop", id=job)
    eventually(lambda: client.act("terminal.read", id=job)["status"] not in ("queued", "running"),
               seconds=3)
    time.sleep(4.2)
    assert not (root / "late.txt").exists()


def test_restricted_desktop(client, project):
    pid, root = project
    chat_id = client.chat(pid)
    path = root / "qa-only.txt"
    path.write_text("QA only")
    result = client.act("desktop", action="launch", chat_id=chat_id, args={"path": str(path)})
    assert result.get("pending")
    approval = waiting_for(client, chat_id)
    assert path.name in approval["detail"]
    client.act("approve", id=approval["id"], allow=False)
    assert not any(a["id"] == approval["id"] for a in client.state()["approvals"])


@pytest.mark.skipif(os.environ.get("QA_DESKTOP") != "1" or sys.platform != "win32",
                    reason="Opt in to a disposable Windows UI Automation test window")
def test_desktop_uia(client, project):
    import secrets
    import subprocess

    pid, root = project
    cid = client.chat(pid, access="full")
    title = "SwarmDesk QA " + secrets.token_hex(4)
    # The title is unique and all UIA requests target only this local window.
    gui = r"""
Add-Type -AssemblyName System.Windows.Forms
$form = New-Object System.Windows.Forms.Form
$form.Text = $env:QA_TITLE
$form.StartPosition = 'Manual'
$form.Left = -15000
$form.Top = -15000
$form.ShowInTaskbar = $false
$button = New-Object System.Windows.Forms.Button
$button.Text = 'Complete test'
$button.Width = 170
$button.Add_Click({ [IO.File]::WriteAllText($env:QA_OUTPUT, 'done') })
$form.Controls.Add($button)
$form.Add_Shown({ [IO.File]::WriteAllText($env:QA_READY, 'ready') })
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 25000
$timer.Add_Tick({ $form.Close() })
$timer.Start()
[void] $form.ShowDialog()
"""
    process = subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", gui],
        cwd=root, env=dict(os.environ, QA_TITLE=title, QA_OUTPUT=str(root / "uia.txt"),
                           QA_READY=str(root / "ready.txt")), creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        def desktop(action, **args):
            return client.act("desktop", chat_id=cid, action=action, args={"title": title, **args})
        eventually(lambda: (root / "ready.txt").exists())
        assert "Complete test" in desktop("tree")["output"]
        desktop("invoke", name="Complete test")
        eventually(lambda: (root / "uia.txt").exists(), seconds=3)
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=5)


@pytest.mark.skipif(os.environ.get("QA_DESKTOP") != "1" or sys.platform != "win32",
                    reason="Opt in to a private Windows control test")
def test_literal_typing():
    from pathlib import Path
    import subprocess
    result = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("typing_probe.py"))],
                            capture_output=True, text=True, timeout=20,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode == 0, result.stderr
    assert "verified" in result.stdout
