"""Fast contract tests. Set SWARMDESK_LIVE_LLAMA=1 for process and RPC tests."""
import asyncio
import hashlib
import os
from pathlib import Path
import struct

import httpx
import psutil
import pytest
from fastapi import FastAPI

from swarm.inference import DEFAULT, SERVER, Inference, Profile, gguf, signature, moe_plan, stable_cache_allocation
from swarm.nodes import validate_node


def tiny_header(path):
    def string(s):
        return struct.pack("<Q", len(s)) + s.encode()

    data = (b"GGUF" + struct.pack("<IQQ", 3, 1, 3)
            + string("tokenizer.ggml.tokens") + struct.pack("<IIQ", 9, 8, 1) + string("x")
            + string("general.architecture") + struct.pack("<I", 8) + string("llama")
            + string("llama.block_count") + struct.pack("<II", 4, 6))
    path.write_bytes(data)
    return path


def test_metadata_and_invalid_input(tmp_path):
    valid = tiny_header(tmp_path / "a.gguf")
    assert gguf(valid)["layers"] == 6
    for content in (b"GGUF", b"FAKE", b"GGUF\xff", valid.read_bytes()[:27]):
        valid.write_bytes(content)
        with pytest.raises(ValueError):
            gguf(valid)


def test_pool_identity_and_hosts():
    p = Profile(path="model.gguf").model_dump()
    assert signature(p) == signature(dict(p, id="other", name="other", temperature=1))
    for key, value in (("kv", "q8_0"), ("ctx", 4096), ("remote_node", "abc"), ("parallel", 4)):
        assert signature(p) != signature({**p, key: value})
    assert validate_node(dict(host="192.168.1.5", user="worker"))["port"] == 22
    for bad in (dict(host="0.0.0.0"), dict(host="203.0.113.1", user="worker"),
                dict(host="10.5.2.2", user="-bad"), dict(port=-1), dict(device="CUDA;")):
        with pytest.raises(ValueError):
            validate_node(bad)


def test_moe_cache_placement_does_not_change_precision():
    info = dict(experts=32, size_mib=783.77, expert_mib=697.5)
    p = Profile(path="granite.gguf", kv="q8_0").model_dump()
    assert moe_plan(p, info, 6000, 928, 96) == (True, 0, 352)
    assert moe_plan(p, info, 6000, 5000, 96) == (False, 0, 0)
    assert moe_plan(p, info, 900, 928, 96) == (False, 0, 0)
    assert p["kv"] == "q8_0"
    p.update(moe_mode="manual", cpu_moe=True, moe_cache_mib=128)
    assert moe_plan(p, info, 6000, 928, 96) == (True, 0, 128)
    p.update(moe_cache_mib=0)
    assert moe_plan(p, info, 6000, 928, 96) == (True, 0, 0)


def test_cache_allocation_from_log(tmp_path):
    log = tmp_path / "llama.log"
    log.write_text("CUDA0 MoE cache size =   350.57 MiB for 697.50 MiB of host experts, 0% of the misses on the CPU")
    assert stable_cache_allocation(log) == {"allocated_cache_mib": 350.57, "host_expert_mib": 697.5}
    log.write_text("model loaded")
    assert stable_cache_allocation(log) == {}


@pytest.mark.asyncio
async def test_api(tmp_path):
    mgr = Inference(tmp_path / "data")
    app = FastAPI()
    app.include_router(mgr.router)
    model = tiny_header(tmp_path / "x.gguf")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as api:
        assert (await api.post("/models/scan", json={"path": str(model)})).status_code == 200
        result = await api.post("/profiles", json=dict(path=str(model), name="Test", id="local"))
        assert result.status_code == 200, result.text
        assert (await api.post("/profiles", json=dict(id="local", backend="inferssd"))).status_code == 400
        assert (await api.post("/profiles", json=dict(id="local", cpu_moe=True))).status_code == 400
        assert (await api.post("/nodes", json=dict(host="example.com"))).status_code == 400
        assert (await api.post("/nodes", json=dict(port=0))).status_code == 400
        assert (await api.post("/profiles", json=dict(id="local", ctx=512))).json()["ctx"] == 512
        assert (await api.delete("/profiles/local")).status_code == 200
        assert model.is_file()
    assert "local" not in Inference(mgr.folder).profiles


live = pytest.mark.skipif(os.getenv("SWARMDESK_LIVE_LLAMA") != "1" or not SERVER.exists()
                          or not DEFAULT.is_file(), reason="Local b13171 and Qwen required")


@live
@pytest.mark.asyncio
async def test_rpc_and_recovery(tmp_path):
    manager = Inference(tmp_path)
    await manager.start()
    try:
        nodes = await asyncio.gather(*(manager.nodes.add(dict(id=n, device="CPU")) for n in ("A", "B")))
        assert len({n["pid"] for n in nodes}) == 2
        profile = dict(path=str(DEFAULT), id="distributed", rpc=["A", "B"], include_local=False, ctx=2048, parallel=1)
        await manager.save_profile(profile)
        async with manager.lease("distributed") as lm:
            result = await lm.chat([dict(role="user", content="What is 35+7? Reply with only a number.")],
                                   temperature=0, max_tokens=10)
            assert result["choices"][0]["message"]["content"].strip() == "42"
            log = lm.logfile.read_text(encoding="utf8", errors="replace")
            for n in nodes:
                assert any(f":{n['rpc_port']}]" in line and "model buffer size" in line for line in log.splitlines())
            await lm.sample()
            assert lm.metrics["output_tokens"] > 0
            assert lm.metrics["context_peak_tokens"] > 0
        await manager.stop("distributed")
        proc = psutil.Process(nodes[1]["pid"])
        assert "rpc-server" in proc.name()
        proc.terminate()
        await asyncio.to_thread(proc.wait, timeout=5)
        await manager.nodes.refresh()
        assert manager.nodes.rows["B"]["state"] == "offline"
        assert (await manager.nodes.connect("B"))["state"] == "online"
    finally:
        await manager.close()


@live
@pytest.mark.asyncio
async def test_profile_sharing_and_remote_worker(tmp_path):
    mgr = Inference(tmp_path)
    await mgr.start()
    try:
        await mgr.nodes.add(dict(id="local"))
        for name, temperature in (("a", .7), ("b", .2)):
            await mgr.save_profile(dict(id=name, path=str(DEFAULT), ctx=2048, gpu_layers=0, threads=3,
                                        remote_node="local", temperature=temperature, parallel=2))
        async with mgr.lease("a") as a, mgr.lease("b") as b:
            assert a.worker_pid == b.worker_pid and a.profile["temperature"] != b.profile["temperature"]
            assert a.worker_pid != a.proc.pid
            assert a.profile["id"] == "a" and b.profile["id"] == "b"
            assert (await mgr.status())["running"][0]["active"] == 2
            async with httpx.AsyncClient(trust_env=False) as client:
                assert (await client.get(a.base_url + "/models")).status_code == 401
            with pytest.raises(ValueError):
                await mgr.stop("a")
            assert "42" in (await b.chat([dict(role="user", content="What is 7*6? Reply with only a number.")],
                                         temperature=0, max_tokens=10))["choices"][0]["message"]["content"]
        await mgr.stop("b")
        assert not psutil.pid_exists(a.worker_pid)
    finally:
        await mgr.close()


@pytest.mark.skipif(os.getenv("SWARMDESK_LIVE_HF") != "1", reason="Network download")
@pytest.mark.asyncio
async def test_hf_public_download(tmp_path):
    manager = Inference(tmp_path)
    job = await manager.download("ggml-org/models", "tinyllamas/stories260K.gguf")
    await manager.jobs[job["id"]]
    assert job["state"] == "complete", job
    digest = hashlib.sha256(Path(job["path"]).read_bytes()).hexdigest()
    assert digest == "270cba1bd5109f42d03350f60406024560464db173c0e387d91f0426d3bd256d"
