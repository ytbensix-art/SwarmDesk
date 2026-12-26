"""Guard rails of the generation queue and model pool."""

import asyncio
import os
from types import SimpleNamespace

import pytest

from swarm.inference import DEFAULT, SERVER, Inference
from swarm.nodes import RESERVE, MIB
from swarm.service import Service
from swarm.storage import Store
from swarm.team import Team


@pytest.mark.asyncio
async def test_below_reserve_will_not_queue(tmp_path, monkeypatch):
    service = Service(Store(tmp_path))
    team = Team(service)
    assert RESERVE == 4096
    monkeypatch.setattr(
        "swarm.team.psutil.virtual_memory", lambda: SimpleNamespace(available=(RESERVE - 1) * MIB)
    )
    try:
        with pytest.raises(ValueError, match="4 GiB"):
            async with team.slot({}, {"id": "probe"}, 0):
                pytest.fail("Started a generation below the RAM reserve")
        assert not team.queue and not team.running
        assert not service.inf.sessions
    finally:
        await service.inf.close()
        service.db.conn.close()


@pytest.mark.skipif(
    os.environ.get("SWARMDESK_LIVE_LLAMA") != "1" or not SERVER.exists() or not DEFAULT.is_file(),
    reason="Requires a real GGUF",
)
@pytest.mark.asyncio
async def test_budget_rejection_and_idle_release(tmp_path):
    manager = Inference(tmp_path)
    await manager.start()
    try:
        base = dict(path=str(DEFAULT), gpu_layers=0, ctx=2048, kv="f16", parallel=1)
        await manager.save_profile(dict(base, id="small", ram_mib=512))
        with pytest.raises(ValueError, match="4 ГиБ"):
            async with manager.lease("small"):
                pytest.fail("Loaded a model exceeding its RAM budget")
        assert not manager.sessions and not manager.loading
        assert manager.profiles["small"]["kv"] == "f16"
        assert manager.profiles["small"]["path"] == str(DEFAULT)
        await manager.save_profile(dict(base, id="idle", idle_sec=1))
        async with manager.lease("idle") as lm:
            assert lm.budget["reserve_mib"] == 4096
            await asyncio.sleep(3.4)
            assert lm.proc.poll() is None and manager.sessions
        async with asyncio.timeout(20):
            while manager.sessions or lm.proc.poll() is None:
                await asyncio.sleep(0.1)
        assert not manager.errors.get("idle")
    finally:
        await manager.close()
