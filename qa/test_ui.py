"""Black-box browser acceptance against built web/dist and a throwaway server.

Enable via QA_BROWSER=1. For inspection, QA_SCREENSHOTS may name a directory
under qa/. Only synthetic projects are shown. No key is displayed.
"""
import os
import subprocess

import pytest

from conftest import QA, ROOT, Sandbox, eventually


pytestmark = pytest.mark.skipif(os.environ.get("QA_BROWSER") != "1", reason="Set QA_BROWSER=1 for Playwright")


@pytest.fixture(params=["desktop", "phone"])
def browser_case(tmp_path, request):
    from playwright.sync_api import sync_playwright

    assert (ROOT / "web/dist/index.html").is_file(), "Build the web bundle first"
    sandbox = Sandbox(tmp_path)
    try:
        sandbox.start()
        with sync_playwright() as pw:
            kind = request.param
            if kind == "phone":
                browser = pw.webkit.launch(headless=True)
                opts = dict(pw.devices["iPhone 15"], color_scheme="light")
            else:
                browser = pw.chromium.launch(channel="chrome", headless=True)
                opts = dict(viewport={"width": 1440, "height": 900}, color_scheme="light")
            context = browser.new_context(**opts)
            page = context.new_page()
            page.set_default_timeout(7500)
            errors = []
            def monitor(req):
                if not req.url.startswith((sandbox.url + "/", "data:", "blob:")):
                    errors.append("external request")
            def check_response(resp):
                if resp.status >= 400 and resp.status != 401:
                    errors.append((resp.url.split("?")[0], resp.status))
            page.on("pageerror", lambda exc: errors.append(str(exc)[:180]))
            page.on("request", monitor)
            page.on("response", check_response)

            def check_view(label):
                page.evaluate("document.fonts.ready.then(() => true)")
                issue = page.evaluate("""() => {
                    let failures=[];
                    for (let x of document.querySelectorAll('html,body,#root,.shell,.main,.bar,.dock,.dock-scroll,.popover,dialog[open]')){
                      if (x.clientWidth && x.scrollWidth>x.clientWidth+2)
                        failures.push([x.tagName,x.className,x.clientWidth,x.scrollWidth]);
                    }
                    for(let x of document.querySelectorAll('button,input,textarea,select')){
                      if(!x.clientWidth || x.closest('[aria-hidden="true"]'))continue;
                      let rect=x.getBoundingClientRect();
                      if(rect.left < -2 || rect.right > innerWidth+2)
                        failures.push([x.tagName,x.className,x.getAttribute('aria-label'),Math.round(rect.left),Math.round(rect.right)]);
                    }
                    return failures;
                }""")
                if folder := os.environ.get("QA_SCREENSHOTS"):
                    output = (QA / folder).resolve()
                    assert output.is_relative_to(QA) and output != QA
                    output.mkdir(exist_ok=True, parents=True)
                    page.screenshot(path=str(output / f"{kind}-{label}.png"), scale="css", animations="disabled")
                assert not issue, f"Overflow at {kind} {label}: {issue}"
                assert not errors, errors
            try:
                yield kind, page, check_view, sandbox
            finally:
                context.close()
                browser.close()
    finally:
        sandbox.stop()


def test_login_and_workspace(browser_case):
    from playwright.sync_api import expect

    kind, page, check_view, sandbox = browser_case
    phone = kind == "phone"
    page.goto(sandbox.url)
    expect(page.get_by_text("Подключить устройство")).to_be_visible()
    check_view("login")
    page.get_by_role("button", name="EN", exact=True).click()
    page.get_by_role("button", name="Dark theme").click()
    page.reload()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.get_by_label("Access key").fill(sandbox.key)
    device = "Phone QA" if phone else "Desktop QA"
    page.get_by_label("Device name").fill(device)
    page.get_by_role("button", name="Connect", exact=True).click()
    expect(page.locator(".shell")).to_be_visible()
    check_view("empty")
    if phone:
        page.get_by_role("button", name="Show menu").click()
    page.locator(".folder-head").get_by_role("button", name="Open folder").click()
    modal = page.get_by_role("dialog")
    project_path = sandbox.root / "local project"
    modal.get_by_label("Folder on the SwarmDesk host").fill(str(project_path))
    modal.get_by_label("Name", exact=True).fill("QA Build")
    modal.get_by_label("Create folder if missing").check()
    check_view("modal")
    modal.get_by_role("button", name="Open project").click()
    expect(modal).not_to_be_visible()
    assert project_path.is_dir()
    note = project_path / "note.txt"
    note.write_text("Original file\n", encoding="utf-8")
    for command in (["init"], ["add", "-f", "note.txt"], ["commit", "-m", "Test fixture"]):
        subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull, "-c", "user.name=QA",
                        "-c", "user.email=qa@example.invalid", "-c", "commit.gpgSign=false",
                        *command], cwd=project_path, capture_output=True, check=True)
    note.write_text("Hello, SwarmDesk\n", encoding="utf-8")
    expect(page.locator(".crumb")).to_contain_text("QA Build")
    check_view("workspace")
    with sandbox.client(name="API QA") as api:
        state = api.state()
        pid = next(p["id"] for p in state["projects"] if p["name"] == "QA Build")
        browser_id = next(d["id"] for d in state["devices"] if d["name"] == device)
        api.chat(pid, title="QA orchestration", mode="ultra", goal=True, criteria="Review changes")
        api.chat(pid, title="Another session", mode="plan")
        if phone:
            page.get_by_role("button", name="Show menu").click()
        item = page.get_by_role("button", name="QA orchestration")
        expect(item).to_be_visible()
        page.get_by_placeholder("Search chats").fill("orchestration")
        expect(page.get_by_role("button", name="Another session")).not_to_be_visible()
        check_view("search")
        item.click()
        expect(page.locator(".crumb")).to_contain_text("QA orchestration")
        page.reload()
        expect(page.locator(".crumb")).to_contain_text("QA orchestration")
        check_view("chat")
        page.get_by_role("button", name="Plan", exact=True).click()
        expect(page.get_by_role("button", name="Plan", exact=True)).to_have_attribute("aria-pressed", "true")
        page.get_by_role("combobox", name="Reasoning", exact=True).select_option("high")
        expect(page.get_by_role("combobox", name="Reasoning", exact=True)).to_have_value("high")
        page.get_by_title("Review changes", exact=True).click()
        page.get_by_label("Completion criteria").fill("Check the test workspace")
        page.get_by_role("button", name="Set goal", exact=True).click()
        expect(page.get_by_title("Check the test workspace", exact=True)).to_be_visible()
        updated = next(c for c in api.state()["chats"] if c["title"] == "QA orchestration")
        assert updated["mode"] == "plan" and updated["reasoning"] == "high"
        assert updated["criteria"] == "Check the test workspace" and updated["goal"]
        permissions = page.get_by_role("combobox", name="Permissions", exact=True)
        page.once("dialog", lambda dialog: dialog.dismiss())
        permissions.select_option("full")
        expect(permissions).to_have_value("restricted")
        assert api.get("chats", updated["id"])["access"] == "restricted"
        page.once("dialog", lambda dialog: dialog.accept())
        permissions.select_option("full")
        eventually(lambda: api.get("chats", updated["id"])["access"] == "full")
        expect(permissions).to_have_value("full")
        permissions.select_option("auto")
        eventually(lambda: api.get("chats", updated["id"])["access"] == "auto")
        expect(permissions).to_have_value("auto")
        query = api.act("terminal", chat_id=updated["id"], command="pwd")
        assert query["code"] == 0 and not query["pending"]
        permissions.select_option("restricted")
        eventually(lambda: api.get("chats", updated["id"])["access"] == "restricted")
        expect(permissions).to_have_value("restricted")
        permissions.select_option("auto")
        eventually(lambda: api.get("chats", updated["id"])["access"] == "auto")
        terminal = api.act("terminal", chat_id=updated["id"], command="echo QA")
        assert terminal["pending"]
        deny = page.get_by_role("button", name="Deny", exact=True)
        expect(deny).to_be_visible()
        check_view("approval")
        deny.click()
        expect(deny).not_to_be_visible()
        eventually(lambda: api.act("terminal.read", id=terminal["id"])["status"] == "denied")
        page.locator("nav").get_by_role("button", name="Tools").click()
        check_view("tools")
        page.locator(".popover").get_by_role("button", name="Projects", exact=True).click()
        pane = page.locator(".dock")
        tools = pane.get_by_role("combobox", name="Tools")
        for panel in ("projects", "metrics", "schedules", "memory", "backups", "extensions",
                      "notifications", "devices", "settings", "models", "nodes", "progress", "agents",
                      "desktop", "terminal", "files", "diff"):
            tools.select_option(panel)
            expect(tools).to_have_value(panel)
            expect(pane.locator(".dock-scroll"), f"Panel {panel} must render").not_to_be_empty()
            page.wait_for_timeout(100)
            check_view(panel)
            if panel == "schedules":
                pane.get_by_role("button", name="Add automation").click()
                pane.get_by_label("Name", exact=True).fill("QA reminder")
                pane.get_by_label("Task", exact=True).fill("Check logs")
                pane.get_by_label("Run condition").fill("exists:later.txt")
                check_view("schedule-edit")
                pane.get_by_role("button", name="Save", exact=True).click()
                expect(pane).to_contain_text("QA reminder")
                assert api.state()["schedules"][0]["condition"] == "exists:later.txt"
            if panel == "memory":
                pane.get_by_role("button", name="New memory").click()
                pane.get_by_label("Memory", exact=True).fill("Only local QA")
                pane.get_by_role("button", name="Save", exact=True).click()
                expect(pane).to_contain_text("Only local QA")
                assert api.state()["memory"][0]["project_id"] == pid
            if panel == "backups":
                pane.get_by_role("button", name="Back up QA Build").click()
                expect(pane.get_by_role("button", name="Restore").first).to_be_visible()
                assert api.state()["backups"][0]["project_id"] == pid
            if panel == "files":
                pane.get_by_text("note.txt", exact=False).first.click()
                expect(pane).to_contain_text("Hello, SwarmDesk")
                check_view("file-open")
            if panel == "terminal":
                pane.get_by_label("Command", exact=True).fill("pwd")
                pane.get_by_role("button", name="Run", exact=True).click()
                expect(pane.locator("pre.terminal")).to_contain_text(query["text"])
                pane.get_by_label("Command", exact=True).fill("echo QA-OK")
                pane.get_by_role("button", name="Run", exact=True).click()
                pane.get_by_role("button", name="Allow", exact=True).click()
                expect(pane.locator("pre.terminal")).to_contain_text("QA-OK")
                expect(pane).to_contain_text("Exit code 0")
                check_view("terminal-complete")
            if panel == "diff":
                expect(pane).to_contain_text("-Original file")
                expect(pane).to_contain_text("+Hello, SwarmDesk")
        pane.get_by_role("button", name="Close", exact=True).click()
        expect(pane).not_to_be_visible()
        api.act("device.revoke", id=browser_id)
        expect(page.get_by_text("Connect device")).to_be_visible(timeout=10000)
        check_view("revoked")


def test_link_login(browser_case):
    from playwright.sync_api import expect

    kind, page, check_view, sandbox = browser_case
    page.goto(sandbox.url + "/#key=" + sandbox.key)
    expect(page.locator(".shell")).to_be_visible()
    assert "#" not in page.url
    assert not page.evaluate("""key => [localStorage,sessionStorage].some(
       store => Object.values(store).some(value => value.includes(key)))""", sandbox.key)
    page.reload()
    expect(page.locator(".shell")).to_be_visible()
    check_view("ru")
