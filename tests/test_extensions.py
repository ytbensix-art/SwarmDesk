"""Check the real plugin and skill registries of the pinned OpenCode binary."""

import asyncio
import os

import pytest

from swarm.opencode import Turn
from swarm.service import Service
from swarm.storage import Store


class InspectEngine(Turn):
    async def talk(self, prompt):
        async with asyncio.timeout(15):
            while True:
                servers = await self.request("GET", "/mcp")
                if any(x["name"] == "desk" and x["status"]["status"] == "connected" for x in servers):
                    break
                await asyncio.sleep(0.15)
        models = await self.request("GET", "/model")
        assert {(m["providerID"], m["id"]) for m in models} == {("swarm", "local")}
        assert all(m["settings"]["baseURL"] == self.lm.base_url for m in models)
        assert any(s["id"] == "local-check" for s in await self.request("GET", "/skill"))
        plugins = await self.request("GET", "/plugin")
        active = [p["id"] for p in plugins if p["state"]["status"] == "active"]
        assert ("desk-check" in active) == (self.c["access"] == "full")


@pytest.mark.skipif(os.environ.get("SWARMDESK_LIVE") != "1", reason="Uses installed OC + llama-server")
@pytest.mark.asyncio
async def test_opencode_registry_policy(tmp_path):
    service = Service(Store(tmp_path / "home"))
    await service.start()
    try:
        root = tmp_path / "workspace"
        project = await service.action(dict(op="project.add", create=True, path=str(root)))
        extensions = tmp_path / "fixtures"
        skill = extensions / "local-check"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            "---\nname: local-check\ndescription: Test local skill.\n---\nReturn 3889.", encoding="utf8"
        )
        (extensions / "index.ts").write_text(
            'export default {id: "desk-check", setup(ctx) {console.log("desk-test-loaded")}}',
            encoding="utf8",
        )
        for kind, file in [("skill", skill / "SKILL.md"), ("plugin", extensions)]:
            await service.action(dict(op="extension.add", kind=kind, path=str(file), name=kind))
        async with service.inf.lease() as lm:
            for access in ("restricted", "full"):
                chat = service.chat(dict(project_id=project["id"], access=access, mode="agent"))
                root_agent = service.team.root(chat)
                await InspectEngine(service.team, chat, root_agent, lm, root, "agent").run("")
    finally:
        await service.close()
