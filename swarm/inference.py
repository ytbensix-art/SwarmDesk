"""Managed llama.cpp sessions. No fallback to a cloud provider."""
import asyncio
from contextlib import asynccontextmanager, suppress
from copy import copy
import hashlib
import json
import math
import mmap
import os
from pathlib import Path
import re
import secrets
import shutil
import struct
import subprocess
import sys
import threading
import time
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
import httpx
import psutil
from pydantic import BaseModel, ConfigDict, Field

from .nodes import (BUILD, HIDDEN, MIB, RESERVE, RUNTIME, SUFFIX, Link, Nodes, child_env, free_port,
                    hardware, new_id, read_json, terminate, write_json)

SERVER = RUNTIME / ("llama-server" + SUFFIX)
EXPERIMENTAL = RUNTIME.parent / "inferssd-261211.614-windows-x64-cuda/bin/inferssd-server.exe"
DEFAULT = Path(os.getenv("SWARMDESK_MODEL", "D:/Qwen_Qwen3.5-4B-Q4_K_M.gguf"))
CORES = max(1, psutil.cpu_count(logical=False) or 1)
SAMPLING = ("temperature", "top_p", "top_k", "min_p", "repeat_penalty", "max_tokens")


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    id: str = Field(default_factory=new_id, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    name: str = Field(default="GGUF", min_length=1, max_length=128)
    path: str = Field(min_length=1)
    ctx: int = Field(16384, ge=512, le=1048576)
    parallel: int = Field(2, ge=1, le=32)
    threads: int = Field(CORES, ge=1, le=1024)
    gpu_layers: int = Field(-1, ge=-1, le=999)
    kv: Literal["f16", "q8_0", "q4_0"] = "f16"
    reasoning: Literal["on", "off", "auto"] = "off"
    reasoning_budget: int = Field(-1, ge=-1, le=1048576)
    temperature: float = Field(.3, ge=0, le=5)
    top_p: float = Field(.95, gt=0, le=1)
    top_k: int = Field(40, ge=0, le=500000)
    min_p: float = Field(.05, ge=0, le=1)
    repeat_penalty: float = Field(1, gt=0, le=10)
    max_tokens: int = Field(4096, ge=1, le=1048576)
    ram_mib: int = Field(0, ge=0)
    vram_mib: int = Field(0, ge=0)
    idle_sec: int = Field(300, ge=0, le=604800)
    load_mode: Literal["auto", "mmap", "none", "dio"] = "auto"
    lazy_mode: Literal["auto", "on", "off"] = "auto"
    cpu_moe: bool = False
    n_cpu_moe: int = Field(0, ge=0, le=999)
    moe_cache_mib: int = Field(0, ge=0)
    moe_cache_cpu_share: float = Field(0, ge=0, le=1)
    moe_mode: Literal["auto", "manual"] = "auto"
    rpc: list[str] = Field(default_factory=list, max_length=15)
    split: list[float] = Field(default_factory=list, max_length=16)
    include_local: bool = True
    remote_node: str = ""
    backend: Literal["llama", "inferssd"] = "llama"
    ssd_prefetch: int = Field(4, ge=0, le=64)


def gguf(path, measure_experts=False, _part=False):
    path = Path(path).expanduser().resolve()
    if path.suffix.lower() != ".gguf" or not path.is_file():
        raise ValueError(f"Файл GGUF не найден: {path}")
    meta = {}
    size = path.stat().st_size
    expert_bytes = 0
    with path.open("rb") as handle, (
            mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) if measure_experts and size else handle
    ) as stream:
        def integer(fmt="Q"):
            try:
                return struct.unpack("<" + fmt, stream.read(struct.calcsize("<" + fmt)))[0]
            except struct.error as exc:
                raise ValueError("Повреждённый заголовок GGUF") from exc

        def string():
            n = integer()
            if n > 1024 * 1024 or stream.tell() + n > size:
                raise ValueError("Некорректная длина строки GGUF")
            return stream.read(n).decode("utf8", "replace")

        if stream.read(4) != b"GGUF" or integer("I") not in (2, 3):
            raise ValueError("Ожидался GGUF версии 2 или 3 с весами")
        tensors = integer()
        keys = integer()
        if not 1 <= tensors <= 1000000 or not 1 <= keys <= 65536:
            raise ValueError("Некорректное количество тензоров или полей GGUF")
        for _ in range(keys):
            key, kind = string(), integer("I")
            if not measure_experts and key.startswith("tokenizer.") and meta.get("general.architecture"):
                break
            if kind == 9:  # Skip compact numeric arrays. Token strings are not needed.
                element, count = integer("I"), integer()
                if element == 8 and count <= 2000000:
                    for _ in range(count):
                        length = integer()
                        if length > size - stream.tell():
                            raise ValueError("Повреждённый массив строк GGUF")
                        stream.seek(length, 1)
                    continue
                if element in (8, 9) or element > 12:
                    raise ValueError("Неподдерживаемый тип массива GGUF")
                length = count * (1, 1, 2, 2, 4, 4, 4, 1, 0, 0, 8, 8, 8)[element]
                if length > size - stream.tell():
                    raise ValueError("Повреждённый массив GGUF")
                stream.seek(length, 1)
                continue
            if kind > 12:
                raise ValueError("Неподдерживаемый тип поля GGUF")
            value = string() if kind == 8 else integer("BbHhIif?xxQqd"[kind])
            if key in ("general.architecture", "general.name", "general.type", "general.alignment") or key.endswith(
                (".block_count", ".expert_count", ".context_length", ".embedding_length", ".full_attention_interval",
                 ".attention.head_count_kv", ".attention.head_count", ".attention.key_length", ".attention.value_length")
            ):
                meta[key] = value
        if measure_experts:
            offsets = []
            for _ in range(tensors):
                name = string()
                dims = integer("I")
                if not 1 <= dims <= 4:
                    raise ValueError("Некорректная размерность тензора GGUF")
                stream.seek(dims * 8 + 4, 1)
                offsets.append((integer(), "_exps." in name))
            alignment = int(meta.get("general.alignment", 32))
            if not 1 <= alignment <= 65536:
                raise ValueError("Некорректное выравнивание GGUF")
            start = math.ceil(stream.tell() / alignment) * alignment
            offsets.sort()
            offsets.append((size - start, False))
            for (offset, is_expert), (end, _) in zip(offsets, offsets[1:]):
                if end < offset:
                    raise ValueError("Повреждённые смещения тензоров GGUF")
                if is_expert:
                    expert_bytes += end - offset
    if _part:
        return expert_bytes
    arch = meta.get("general.architecture", "")
    if not arch or arch == "clip" or meta.get("general.type", "model") != "model":
        raise ValueError("Нужна языковая модель GGUF")
    shards = re.fullmatch(r"(.+)-(\d{5})-of-(\d{5})\.gguf", path.name, re.I)
    if shards:
        base, first, n = shards.groups()
        if first != "00001" or not 1 <= int(n) <= 4096:
            raise ValueError("Выберите первый сегмент GGUF")
        parts = [path.parent / f"{base}-{i:05d}-of-{n}.gguf" for i in range(1, int(n) + 1)]
        size = sum(part.stat().st_size for part in parts)
        if measure_experts:
            expert_bytes += sum(gguf(part, True, _part=True) for part in parts[1:])

    def number(field):
        return int(meta.get(f"{arch}.{field}", 0))

    width = number("embedding_length") // max(1, number("attention.head_count"))
    key_width = number("attention.key_length") or width
    value_width = number("attention.value_length") or width
    return dict(path=str(path), name=path.name, size_mib=round(size / MIB, 2), architecture=arch,
                expert_mib=round(expert_bytes / MIB, 2) if measure_experts else None,
                experts=number("expert_count"), layers=number("block_count"), context=number("context_length"),
                attention_interval=max(1, number("full_attention_interval")),
                kv_width=number("attention.head_count_kv") * (key_width + value_width))


def initial_config(folder):
    models = [gguf(DEFAULT)] if DEFAULT.is_file() else []
    profiles = [Profile(id="default", name=DEFAULT.stem, path=models[0]["path"]).model_dump()] if models else []
    return dict(profiles=profiles, directories=[str(folder / "models")], models=models, probes={})


def signature(profile):
    opts = {k: v for k, v in profile.items() if k not in {"id", "name", "idle_sec", *SAMPLING}}
    return hashlib.sha256(json.dumps(opts, sort_keys=True).encode()).hexdigest()[:16]


def moe_plan(p, info, ram, vram, kv):
    """Select host placement and reserve a GPU cache only for actually offloaded experts."""
    if not info["experts"] or p["backend"] != "llama":
        return False, 0, 0
    if p["moe_mode"] == "manual" or p["cpu_moe"] or p["n_cpu_moe"] or p["moe_cache_mib"]:
        return p["cpu_moe"], p["n_cpu_moe"], p["moe_cache_mib"]
    expert = info["expert_mib"] or 0
    if p["rpc"] or not expert or vram == 0 or ram < expert + 768:
        return False, 0, 0
    # Keep the whole model resident if feasible. Otherwise keep experts on the CPU
    # and use the remaining VRAM for 32 MiB cache increments. Never change KV types.
    total = info["size_mib"] + kv + 384
    if total <= vram:
        return False, 0, 0
    remaining = vram - (total - expert)
    cache = max(0, math.floor(min(expert, remaining) / 32) * 32)
    return True, 0, cache if cache >= 64 else 0


def stable_cache_allocation(logfile):
    """llama.cpp rounds the requested MiB budget to whole expert slots."""
    with logfile.open("rb") as stream:
        startup = stream.read(4 * MIB)
    matches = re.findall(rb"MoE cache size\s*=\s*([0-9.]+) MiB for ([0-9.]+) MiB of host experts", startup)
    if not matches:
        return {}
    return {"allocated_cache_mib": round(sum(float(row[0]) for row in matches), 2),
            "host_expert_mib": round(sum(float(row[1]) for row in matches), 2)}


class Session:
    def __init__(self, profile, port, key, proc, logfile, budget):
        self.profile = profile
        self.ctx = profile["ctx"]
        self.parallel = profile["parallel"]
        self.api_key = key
        self.base_url = f"http://127.0.0.1:{port}/v1"
        self.model = "swarm-" + signature(profile)
        self.proc = proc
        self.worker_pid = proc.pid
        self.remote = None
        self.logfile = logfile
        self.active = 0
        self.slots = asyncio.Semaphore(self.parallel)
        self.last = time.monotonic()
        self.idle_sec = profile["idle_sec"]
        self.budget = budget
        self.metrics = dict(prompt_tokens=0, output_tokens=0, tokens_per_second=0, rss_mib=0,
                            prompt_tokens_seconds=0, context_peak_tokens=0, moe_cache_hits=None,
                            moe_cache_misses=None, ssd_read_mib=None)
        self.telemetry = None
        self.counters = {"offset": 0, "cache_hits": 0, "cache_misses": 0, "read_bytes": 0}
        self.sample_lock = asyncio.Lock()
        self.client = httpx.AsyncClient(headers={"Authorization": "Bearer " + key}, timeout=600, trust_env=False)

    async def chat(self, messages, **options):
        params = {k: self.profile[k] for k in SAMPLING}
        params.update(options)
        params.update(model=self.model, messages=messages, stream=False)
        result = await self.client.post(self.base_url + "/chat/completions", json=params)
        if result.is_error:
            raise RuntimeError(f"llama.cpp HTTP {result.status_code} {result.text[:450]}")
        data = result.json()
        if speed := data.get("timings", {}).get("predicted_per_second"):
            self.metrics["tokens_per_second"] = round(speed, 2)
        if speed := data.get("timings", {}).get("prompt_per_second"):
            self.metrics["prompt_tokens_seconds"] = round(speed, 2)
        return data

    def _events(self):
        # Position events include cache misses and direct read byte counts. Do not add
        # redundant prefill summaries which describe the same disk reads.
        counters = self.counters
        with self.telemetry.open("rb") as events:
            events.seek(counters["offset"])
            for _ in range(25000):
                line = events.readline()
                if not line.endswith(b"\n"):
                    break
                counters["offset"] += len(line)
                event = json.loads(line)
                if event.get("ev") == "ssd.place.layer":
                    for k in ("cache_hits", "cache_misses", "read_bytes"):
                        counters[k] += int(event.get(k, 0))
        return dict(moe_cache_hits=counters["cache_hits"], moe_cache_misses=counters["cache_misses"],
                    ssd_read_mib=round(counters["read_bytes"] / MIB, 2))

    async def sample(self):
        async with self.sample_lock:
            await self._sample()

    async def _sample(self):
        if self.telemetry:
            with suppress(OSError, ValueError):
                self.metrics.update(await asyncio.to_thread(self._events))
        elif not self.remote and self.budget.get("moe_cache_mib") and "allocated_cache_mib" not in self.budget:
            with suppress(OSError, ValueError):
                self.budget.update(await asyncio.to_thread(stable_cache_allocation, self.logfile))
        if not self.remote:
            with suppress(psutil.Error):
                self.metrics["rss_mib"] = round(psutil.Process(self.proc.pid).memory_info().rss / MIB, 2)
        with suppress(httpx.HTTPError, ValueError):
            result = await self.client.get(self.base_url[:-3] + "/metrics", timeout=1.5)
            for line in result.text.splitlines():
                if not line.startswith("llamacpp:"):
                    continue
                key, value = line.split()[:2]
                field = {"prompt_tokens_total": "prompt_tokens", "tokens_predicted_total": "output_tokens",
                         "prompt_tokens_seconds": "prompt_tokens_seconds", "n_tokens_max": "context_peak_tokens",
                         "predicted_tokens_seconds": "tokens_per_second"}.get(key[9:])
                if field and math.isfinite(float(value)) and float(value) > 0:
                    self.metrics[field] = round(float(value), 2)

    def status(self):
        return dict(id=signature(self.profile), profile_id=self.profile["id"], model=self.model, pid=self.worker_pid,
                    remote_node=self.profile["remote_node"], backend=self.profile["backend"],
                    active=self.active, ctx=self.ctx, parallel=self.parallel, rpc=self.profile["rpc"],
                    idle_seconds=int(time.monotonic() - self.last), budget=self.budget, **self.metrics)

    async def close(self):
        if self.remote:
            await self.remote.close()
        else:
            await terminate(self.proc)
        await self.client.aclose()


class Inference:
    def __init__(self, data_dir):
        self.folder = Path(data_dir).resolve()
        for name in ("models", "logs"):
            (self.folder / name).mkdir(parents=True, exist_ok=True)
        self.config = self.folder / "inference.json"
        saved = read_json(self.config, None) or initial_config(self.folder)
        for p in saved["profiles"]:
            if "moe_mode" not in p and (p.get("cpu_moe") or p.get("n_cpu_moe") or p.get("moe_cache_mib")):
                p["moe_mode"] = "manual"
        self.profiles = {p["id"]: Profile(**p).model_dump() for p in saved["profiles"]}
        self.directories = saved["directories"]
        self.models = saved["models"]
        self.probes = saved["probes"]
        self.downloads = {}
        self.jobs = {}
        self.sessions = {}
        self.launch_lock = asyncio.Lock()
        self.hw = hardware(False)
        self.errors = {}
        self.loading = {}
        self.router = APIRouter()
        self.nodes = Nodes(self.folder, self.router)
        self.task = None
        self._routes()

    def _save(self):
        write_json(self.config, dict(profiles=list(self.profiles.values()), directories=self.directories,
                                     models=self.models, probes=self.probes))

    async def start(self):
        self.hw = await asyncio.to_thread(hardware)
        if not self.task:
            self.task = asyncio.create_task(self._monitor())

    async def close(self):
        for task in [self.task, *self.jobs.values()]:
            if task:
                task.cancel()
        await asyncio.gather(*(t for t in (self.task, *self.jobs.values()) if t), return_exceptions=True)
        self.task = None
        async with self.launch_lock:
            await asyncio.gather(*(lm.close() for lm in self.sessions.values()))
            self.sessions.clear()
        await self.nodes.close()

    async def status(self):
        return dict(profiles=list(self.profiles.values()), directories=self.directories, models=self.models,
                    probes=self.probes, downloads=list(self.downloads.values()), errors=self.errors,
                    loading=self.loading, experimental=EXPERIMENTAL.is_file(),
                    running=[dict(lm.status(), profile_ids=[k for k, p in self.profiles.items()
                                                           if signature(p) == sig])
                             for sig, lm in self.sessions.items() if lm.proc.poll() is None],
                    hardware=self.hw, nodes=list(self.nodes.rows.values()), build=BUILD if SERVER.exists() else None)

    async def _monitor(self):
        while True:
            await asyncio.sleep(3)
            try:
                self.hw = await asyncio.to_thread(hardware)
                await self.nodes.refresh()
                await asyncio.gather(*(lm.sample() for lm in list(self.sessions.values())))
                async with self.launch_lock:
                    for sig, lm in list(self.sessions.items()):
                        error = ""
                        if lm.proc.poll() is not None:
                            error = f"llama-server завершился, код {lm.proc.returncode}"
                        elif not lm.remote and self.hw["ram_free_mib"] < RESERVE:
                            error = "Выгрузка при низком запасе RAM (< 4 ГиБ)"
                        elif any(n and self.nodes.rows.get(n, {}).get("state") != "online"
                                 for n in [*lm.profile["rpc"], lm.profile["remote_node"]]):
                            error = "Потеряно соединение с узлом RPC"
                        if error or (not lm.active and lm.idle_sec and time.monotonic() - lm.last >= lm.idle_sec):
                            if error:
                                self.errors[lm.profile["id"]] = error
                            await self.sessions.pop(sig).close()
                            if error and self.hw["ram_free_mib"] < RESERVE:
                                break
            except Exception as exc:
                self.errors["monitor"] = str(exc)[:350]

    def _profile(self, profile_id):
        if profile_id not in self.profiles:
            raise ValueError(f"Не найден профиль {profile_id}")
        return self.profiles[profile_id]

    @asynccontextmanager
    async def lease(self, profile_id="default"):
        async with self.launch_lock:
            p = self._profile(profile_id)
            sig = signature(p)
            lm = self.sessions.get(sig)
            if lm and lm.proc.poll() is not None:
                await self.sessions.pop(sig).close()
                lm = None
            if not lm:
                self.loading[profile_id] = int(time.time())
                try:
                    lm = await self._launch(p)
                    self.sessions[sig] = lm
                    self.errors.pop(profile_id, None)
                except Exception as exc:
                    self.errors[profile_id] = str(exc)[:900]
                    raise
                finally:
                    self.loading.pop(profile_id, None)
            lm.active += 1
        try:
            async with lm.slots:
                bound = copy(lm)
                bound.profile = p
                yield bound
        finally:
            lm.active -= 1
            lm.idle_sec = p["idle_sec"]
            lm.last = time.monotonic()

    async def stop(self, profile_id="default"):
        async with self.launch_lock:
            sig = signature(self._profile(profile_id))
            if lm := self.sessions.get(sig):
                if lm.active:
                    raise ValueError("Модель используется. Сначала остановите задачи.")
                await self.sessions.pop(sig).close()
        return {"stopped": True}


    async def _remote(self, p):
        node = self.nodes.rows.get(p["remote_node"])
        if not node or node["state"] != "online":
            raise ValueError("Узел для отдельного сервера недоступен")
        link = Link(node, self.folder)
        lm = None
        try:
            link.launch(model=True)
            payload = json.dumps(p).encode() + b"\n"
            raw = await asyncio.wait_for(asyncio.to_thread(link.request, payload), 340)
            reply = json.loads(raw)
            if reply["build"] != BUILD:
                raise ValueError("Версия llama.cpp на узле не совпадает")
            lm = Session(p, link.port, reply["key"], link.process, link.log, reply["budget"])
            lm.worker_pid = reply["pid"]
            lm.model = reply["model"]
            lm.remote = link
            lm.metrics["rss_mib"] = reply["rss_mib"]
            health = await lm.client.get(lm.base_url + "/models", timeout=8)
            health.raise_for_status()
            return lm
        except BaseException as exc:
            if lm:
                await lm.close()
            else:
                await link.close()
            if isinstance(exc, asyncio.CancelledError):
                raise
            tail = link.log.read_bytes()[-400:].decode("utf8", "replace") if link.log.exists() else ""
            raise RuntimeError(f"Ошибка запуска отдельной модели: {exc} {tail}") from exc

    async def _launch(self, p, *, port=None, model_id=None):
        if p["remote_node"]:
            return await self._remote(p)
        server = EXPERIMENTAL if p["backend"] == "inferssd" else SERVER
        if not server.is_file():
            if server == EXPERIMENTAL:
                raise RuntimeError("Установите экспериментальную сборку: python scripts/install_llama.py --experimental")
            raise RuntimeError("Запустите python scripts/install_llama.py")
        if model_id is None:
            model_id = signature(p)
        info = await asyncio.to_thread(gguf, p["path"])
        hw = await asyncio.to_thread(hardware)
        ram = min(hw["ram_free_mib"] - RESERVE, p["ram_mib"] or math.inf)
        local = hw["gpus"] and p["include_local"] and p["gpu_layers"] != 0
        free = hw["gpus"][0]["free_mib"] if local else 0
        vram = max(0, min(free - 768, p["vram_mib"] or math.inf))
        reserve = max(768, free - vram)
        args = []
        endpoints = []
        weights = []
        devices = []
        remote_mib = 0
        for node_id in p["rpc"]:
            node = self.nodes.rows.get(node_id)
            if not node or node["state"] != "online":
                raise ValueError(f"Узел {node_id} недоступен")
            endpoints.append("127.0.0.1:" + str(node["rpc_port"]))
            devices.append("RPC" + str(len(devices)))
            capacity = self.nodes.capacity(node)
            weights.append(capacity)
            if node["host"] != "127.0.0.1":
                remote_mib += capacity
        if endpoints:
            args += ["--rpc", ",".join(endpoints), "--split-mode", "layer"]
        if local:
            devices.append("CUDA0")
            weights.append(vram)
        if endpoints:
            weights = p["split"] or weights
            if len(weights) != len(devices) or not all(w > 0 for w in weights) or not p["gpu_layers"]:
                raise ValueError("Задайте положительные доли для каждого узла и локальной GPU, если включена")
            args += ["--tensor-split", ",".join(f"{x:.6f}" for x in weights)]
        token_count = p["ctx"] * p["parallel"]
        # Estimate KV separately. Hybrid models also need a recurrent state workspace.
        kv = token_count * (info["kv_width"] or 1024) * (info["layers"] or 32) / info["attention_interval"] * (
            {"f16": 2, "q8_0": 1.1, "q4_0": .6}[p["kv"]]) / MIB
        need = info["size_mib"] + kv + 768
        telemetry = None
        if server == EXPERIMENTAL:
            check_experimental(p, info)
            facts = await asyncio.to_thread(expert_facts, info["path"])
            dense = sum(t["bytes"] for t in facts["tensors"] if "_exps." not in t["name"]) / MIB
            need = dense + kv + 1280
            if ram < 2048:
                raise ValueError("Нужно минимум 2048 МиБ доступной памяти для экспериментальной сборки")
            # The SSD cache gets its own host envelope and uses explicit unbuffered GGUF reads.
            ram = min(ram, 10240) if not p["ram_mib"] else ram
            expert_budget = max(0, int((vram - dense - kv - 768) * MIB)) if local else 0
            telemetry = self.folder / "logs" / f"ssd-{model_id}-{new_id()}.jsonl"
            args += ["--ssd-expert-source", json.dumps(facts["files"]), "--ssd-telemetry", str(telemetry),
                     "--ssd-host-headroom-mib", str(RESERVE), "--ssd-host-budget-mib", str(ram),
                     "--ssd-vram-budget", str(expert_budget), "--ssd-vram-reserve-mib", str(min(8192, reserve)),
                     "--ssd-prefetch-depth", str(p["ssd_prefetch"]), "--defer-experts", "--cpu-moe",
                     "--no-op-offload", "--no-webui"]
        else:
            args += ["--load-mode", p["load_mode"], "--lazy-mode", p["lazy_mode"], "--no-ui", "--verbosity", "4"]
        if ram < 768 or need > ram + vram + remote_mib:
            raise ValueError(f"Недостаточно памяти с запасом 4 ГиБ. Оценка {need:.0f} МиБ, доступно {ram + vram + remote_mib:.0f} МиБ")
        if server == SERVER and info["experts"] and p["moe_mode"] == "auto" and local and not endpoints:
            info = await asyncio.to_thread(gguf, p["path"], True)
        cpu_moe, cpu_layers, cache_mib = moe_plan(p, info, ram, vram, kv)
        if cache_mib > vram or (not info["experts"] and (
                p["cpu_moe"] or p["n_cpu_moe"] or p["moe_cache_mib"])):
            raise ValueError("Для кэша MoE нужны модель с экспертами и доступная VRAM")
        if cpu_moe:
            args += ["--cpu-moe"]
        elif cpu_layers:
            args += ["--n-cpu-moe", str(cpu_layers)]
        if cache_mib:
            args += ["--moe-cache-mib", str(cache_mib), "--moe-cache-cpu-share", str(p["moe_cache_cpu_share"])]
        gpu_layers = p["gpu_layers"]
        if server == EXPERIMENTAL and gpu_layers < 0:
            gpu_layers = "all" if local and vram > dense + kv + 512 else 0
            if gpu_layers == 0 and need > ram:
                raise ValueError("Недостаточно свободной памяти для плотных весов экспериментальной модели")
        elif endpoints and gpu_layers < 0:
            gpu_layers = "all"
        elif gpu_layers < 0:
            gpu_layers = "auto" if vram else 0
        port, key = port or free_port(), secrets.token_urlsafe(32)
        args += ["--device", ",".join(devices) or "none", "--gpu-layers", str(gpu_layers),
                 "--fit", "on" if gpu_layers == "auto" else "off", "--fit-target", str(reserve),
                 "--host", "127.0.0.1", "--port", str(port), "--model", info["path"],
                 "--alias", "swarm-" + model_id, "--offline", "--jinja", "--metrics",
                 "--parallel", str(p["parallel"]), "--ctx-size", str(token_count), "--no-kv-unified",
                 "--threads", str(p["threads"]), "--cache-type-k", p["kv"], "--cache-type-v", p["kv"],
                 "--cache-ram", "0",
                 "--reasoning", p["reasoning"], "--reasoning-budget", str(p["reasoning_budget"]),
                 "--reasoning-format", "deepseek"]
        path = self.folder / "logs" / f"llama-{model_id}.log"
        env = child_env()
        env["LLAMA_API_KEY"] = key
        with path.open("wb") as log:
            proc = subprocess.Popen([str(server), *args], cwd=server.parent, stdout=log, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, env=env, creationflags=HIDDEN)
        budget = dict(ram_mib=ram, vram_mib=vram, estimate_mib=round(need), reserve_mib=RESERVE, split=weights)
        if server == SERVER and info["experts"]:
            budget.update(cpu_moe=cpu_moe, n_cpu_moe=cpu_layers, moe_cache_mib=cache_mib,
                          moe_mode=p["moe_mode"], expert_mib=info["expert_mib"])
        lm = Session(p, port, key, proc, path, budget)
        lm.model = "swarm-" + model_id
        lm.telemetry = telemetry
        try:
            deadline = time.monotonic() + (1200 if endpoints else 300)
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    with path.open("rb") as stream:
                        stream.seek(max(0, path.stat().st_size - 1000))
                        tail = stream.read(1000).decode("utf8", "replace")
                    raise RuntimeError(f"Ошибка llama-server {proc.returncode}. {tail}")
                if psutil.virtual_memory().available < RESERVE * MIB:
                    raise RuntimeError("Загрузка остановлена. Свободно меньше 4 ГиБ RAM")
                with suppress(httpx.HTTPError):
                    result = await lm.client.get(lm.base_url + "/models", timeout=.7)
                    if result.status_code == 200 and result.json().get("data"):
                        health = await lm.client.get(lm.base_url[:-3] + "/health", timeout=1)
                        if health.status_code == 200:
                            await lm.sample()
                            return lm
                await asyncio.sleep(.25)
            raise RuntimeError(f"Превышено время загрузки, журнал {path}")
        except BaseException:
            await lm.close()
            raise

    async def probe(self, profile_id="default"):
        async with self.lease(profile_id) as lm:
            tool = dict(type="function", function=dict(name="lookup", description="Look up a given number",
                        parameters={"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}))
            answer = await lm.chat([dict(role="user", content="Call lookup now with the integer 17. Answer only via the tool.")],
                                   tools=[tool], temperature=0, max_tokens=384)
            msg = answer["choices"][0]["message"]
            ok = False
            with suppress(IndexError, KeyError, TypeError, ValueError):
                action = msg["tool_calls"][0]["function"]
                ok = action["name"] == "lookup" and json.loads(action["arguments"]) == {"n": 17}
            timed = answer.get("timings", {})
            result = dict(tools=ok, reasoning=bool(msg.get("reasoning_content")),
                          tokens_per_second=round(timed.get("predicted_per_second") or 0, 2),
                          usage=answer.get("usage"), timestamp=int(time.time()))
            self.probes[profile_id] = result
            self._save()
            return result

    def _routes(self):
        router = self.router
        router.get("/inference")(self.status)

        @router.post("/profiles/{profile_id}/load")
        async def load_model(profile_id: str):
            try:
                async with self.lease(profile_id) as lm:
                    return lm.status()
            except (RuntimeError, ValueError, OSError) as exc:
                raise HTTPException(400, str(exc)) from exc

        @router.post("/profiles/{profile_id}/stop")
        async def stop_model(profile_id: str):
            try:
                return await self.stop(profile_id)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc

        @router.post("/profiles/{profile_id}/probe")
        async def probe_model(profile_id: str):
            try:
                return await self.probe(profile_id)
            except (RuntimeError, ValueError, OSError, httpx.HTTPError) as exc:
                raise HTTPException(400, str(exc)) from exc


        @router.post("/profiles")
        async def upsert_profile(data: dict):
            try:
                return await self.save_profile(data)
            except (ValueError, TypeError, OSError) as exc:
                raise HTTPException(400, str(exc)) from exc

        @router.delete("/profiles/{profile_id}")
        async def delete_profile(profile_id: str):
            try:
                await self.stop(profile_id)
                del self.profiles[profile_id]
                self.probes.pop(profile_id, None)
                self.errors.pop(profile_id, None)
                self._save()
                return {"deleted": True}
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc

        @router.post("/models/scan")
        async def scan_models(data: dict | None = None):
            try:
                return await self.scan((data or {}).get("path"))
            except (ValueError, TypeError, OSError) as exc:
                raise HTTPException(400, str(exc)) from exc

        @router.get("/models/hf")
        async def hf_files(repo: str):
            try:
                return await hf_list(repo)
            except (ValueError, httpx.HTTPError) as exc:
                raise HTTPException(400, str(exc)) from exc

        @router.post("/models/download")
        async def download(data: dict):
            try:
                return await self.download(data.get("repo"), data.get("file"))
            except (ValueError, TypeError, OSError, httpx.HTTPError) as exc:
                raise HTTPException(400, str(exc)) from exc

        @router.delete("/models/download/{key}")
        async def cancel_download(key: str):
            if job := self.jobs.get(key):
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)
                return self.downloads[key]
            raise HTTPException(404, "Нет активной загрузки с этим id")

    def _register(self, entry):
        self.models = [m for m in self.models if m["path"] != entry["path"]] + [entry]

    async def save_profile(self, data):
        old = self.profiles.get(data.get("id"), {})
        values = {**old, **data}
        if "moe_mode" not in data and any(data.get(k) for k in ("cpu_moe", "n_cpu_moe", "moe_cache_mib")):
            values["moe_mode"] = "manual"
        elif data.get("moe_mode") == "auto":
            values.update(cpu_moe=False, n_cpu_moe=0, moe_cache_mib=0, moe_cache_cpu_share=0)
        if not values.get("id"):
            values.pop("id", None)
            if not self.profiles:
                values["id"] = "default"
        p = Profile(**values).model_dump()
        entry = None
        if p["remote_node"]:
            if p["remote_node"] not in self.nodes.rows or p["rpc"] or p["split"]:
                raise ValueError("Для независимого запуска нужен один узел без RPC-разбиения")
            if not p["path"].lower().endswith(".gguf") or not re.match(r"^(?:[a-zA-Z]:[\\/]|/[^/])", p["path"]):
                raise ValueError("Укажите абсолютный путь к GGUF на узле")
        else:
            entry = await asyncio.to_thread(gguf, p["path"])
            p["path"] = entry["path"]
        if not values.get("name"):
            p["name"] = Path(p["path"]).stem[:128]
        if len(set(p["rpc"])) != len(p["rpc"]) or any(n not in self.nodes.rows for n in p["rpc"]):
            raise ValueError("Выберите существующие уникальные узлы")
        if p["split"] and (not p["rpc"] or any(x <= 0 for x in p["split"])):
            raise ValueError("Доли должны быть положительными и соответствовать узлам")
        if p["lazy_mode"] == "on" and p["load_mode"] in ("none", "dio"):
            raise ValueError("Отложенное чтение требует mmap")
        if p["cpu_moe"] and p["n_cpu_moe"]:
            raise ValueError("Укажите либо все эксперты на CPU, либо число слоёв")
        if p["moe_cache_mib"] and not (p["cpu_moe"] or p["n_cpu_moe"]):
            raise ValueError("Кэш экспертов требует cpu_moe или n_cpu_moe")
        if entry and not entry["experts"] and (p["cpu_moe"] or p["n_cpu_moe"]):
            raise ValueError("Это плотная модель без MoE")
        if p["backend"] == "inferssd":
            check_experimental(p, entry)
        if old and signature(old) != signature(p):
            await self.stop(p["id"])
        if old and old != p:
            self.probes.pop(p["id"], None)
            self.errors.pop(p["id"], None)
        self.profiles[p["id"]] = p
        if entry:
            self._register(entry)
        self._save()
        return p

    async def scan(self, location=None):
        """Index a GGUF by reference. Never recursively traverse a drive root."""
        paths = [Path(location).expanduser().resolve()] if location else list(map(Path, self.directories))
        if location and not paths[0].exists():
            raise ValueError("Путь не найден")

        def entries():
            found = {}
            for path in paths:
                if path.is_file():
                    item = gguf(path)
                    found[item["path"]] = item
                elif path.is_dir():
                    files = path.glob("*") if path.parent == path else path.rglob("*")
                    for file in files:
                        if file.suffix.lower() != ".gguf" or file.is_symlink():
                            continue
                        try:
                            item = gguf(file)
                            found[item["path"]] = item
                        except (ValueError, OSError, TypeError):
                            continue
            return found

        found = await asyncio.to_thread(entries)
        if location and paths[0].is_dir() and str(paths[0]) not in self.directories:
            self.directories.append(str(paths[0]))
        self.models = list({**{m["path"]: m for m in self.models}, **found}.values())
        self._save()
        return self.models

    async def download(self, repo, file):
        listing = await hf_list(repo)
        files = {item["name"]: item for item in listing}
        if file not in files:
            raise ValueError("Нет такого файла GGUF в репозитории")
        names = [file]
        if parts := re.fullmatch(r"(.+)-\d{5}-of-(\d{5})\.gguf", file, re.I):
            base, count = parts.groups()
            if not 1 <= int(count) <= 4096:
                raise ValueError("Некорректное количество частей")
            names = [f"{base}-{i:05d}-of-{count}.gguf" for i in range(1, int(count) + 1)]
            if any(n not in files for n in names):
                raise ValueError("Репозиторий не содержит все части модели")
        items = [files[n] for n in names]
        size = sum(m["bytes"] for m in items)
        if shutil.disk_usage(self.folder).free < size + 256 * MIB:
            raise ValueError("Недостаточно места на диске")
        if any(job["repo"] == repo and job["file"] == names[0] and job["id"] in self.jobs
               for job in self.downloads.values()):
            raise ValueError("Загрузка уже идёт")
        key = new_id()
        task = dict(id=key, repo=repo, file=names[0], received_mib=0, size_mib=round(size / MIB, 2),
                    state="pending", error="")
        self.downloads[key] = task
        job = asyncio.create_task(self._download(task, items))
        self.jobs[key] = job
        job.add_done_callback(lambda _: self.jobs.pop(key, None))
        return task

    async def _download(self, task, items):
        # A dedicated staging directory prevents a scanner from indexing partial downloads.
        key = task["id"]
        root = self.folder / "downloads" / key
        final = self.folder / "models" / key
        try:
            root.mkdir(parents=True, exist_ok=False)
            task["state"] = "downloading"
            received = 0
            async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
                for item in items:
                    url = f"https://huggingface.co/{task['repo']}/resolve/{item['commit']}/{quote(item['name'])}"
                    digest = hashlib.sha256()
                    path = root / item["name"].rsplit("/", 1)[-1]
                    with path.open("xb") as stream:
                        async with client.stream("GET", url, headers=hf_headers()) as response:
                            if response.status_code != 200:
                                raise ValueError(f"Hugging Face HTTP {response.status_code}")
                            async for block in response.aiter_bytes(1 << 20):
                                if stream.tell() + len(block) > item["bytes"]:
                                    raise ValueError("Размер файла не совпадает с данными каталога")
                                digest.update(block)
                                await asyncio.to_thread(stream.write, block)
                                received += len(block)
                                task["received_mib"] = round(received / MIB, 2)
                    if path.stat().st_size != item["bytes"] or (item["sha256"] and digest.hexdigest() != item["sha256"]):
                        raise ValueError("Ошибка проверки размера или SHA-256")
            name = task["file"].rsplit("/", 1)[-1]
            entry = await asyncio.to_thread(gguf, root / name)
            root.rename(final)
            entry["path"] = str(final / name)
            self._register(entry)
            self._save()
            task.update(state="complete", path=entry["path"])
        except asyncio.CancelledError:
            task["state"] = "cancelled"
            raise
        except Exception as exc:
            task.update(state="error", error=type(exc).__name__ if isinstance(exc, httpx.HTTPError) else str(exc)[:500])
        finally:
            if root.is_dir() and root.resolve().parent == (self.folder / "downloads").resolve():
                await asyncio.to_thread(shutil.rmtree, root, True)


def hf_headers():
    token = os.getenv("HF_TOKEN")
    return {"Authorization": "Bearer " + token} if token else {}


async def hf_list(repo):
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,95}", repo or ""):
        raise ValueError("Укажите Hugging Face repo в формате автор/модель")
    async with httpx.AsyncClient(timeout=25, follow_redirects=True) as client:
        result = await client.get(f"https://huggingface.co/api/models/{repo}?blobs=true", headers=hf_headers())
        result.raise_for_status()
        data = result.json()
    if not re.fullmatch("[a-f0-9]{40}", data.get("sha", "")):
        raise ValueError("Некорректный идентификатор ревизии")
    out = []
    for item in data.get("siblings", []):
        name, size = item["rfilename"], item.get("size")
        if not name.lower().endswith(".gguf") or not size or name.split("/")[-1].lower().startswith("mmproj"):
            continue
        if ("\\" in name or ":" in name or any(part in ("", ".", "..") for part in name.split("/"))
                or (os.name == "nt" and os.path.isreserved(name))):
            continue
        out.append(dict(name=name, bytes=size, size_mib=round(size / MIB, 2), commit=data["sha"],
                        sha256=(item.get("lfs") or {}).get("sha256")))
    return out



async def model_worker(port):
    """Serve one private model for the lifetime of the owner's SSH stdio channel."""
    if not 1024 <= port <= 65535:
        raise ValueError("Invalid model port")
    p = Profile.model_validate_json(sys.stdin.buffer.readline(32768)).model_dump()
    model_id = signature(p)
    p["remote_node"] = ""
    if p["rpc"] or p["split"]:
        raise ValueError("Nested node sessions are disabled")
    if not Path(p["path"]).is_absolute() or p["path"].startswith(("\\\\", "//")):
        raise ValueError("Use an absolute local GGUF path on the worker")
    gone = threading.Event()

    def watch():
        try:
            sys.stdin.buffer.read(1)
        finally:
            gone.set()

    threading.Thread(target=watch, daemon=True).start()
    manager = Inference(RUNTIME.parent / "worker")
    task = asyncio.create_task(manager._launch(p, port=port, model_id=model_id))
    try:
        while not task.done():
            if gone.is_set():
                return
            await asyncio.sleep(.2)
        lm = await task
        reply = dict(pid=lm.proc.pid, build=BUILD, key=lm.api_key, model=lm.model,
                     rss_mib=lm.metrics["rss_mib"], budget=lm.budget)
        sys.stdout.buffer.write(json.dumps(reply).encode() + b"\n")
        sys.stdout.buffer.flush()
        while not gone.is_set() and lm.proc.poll() is None:
            if psutil.virtual_memory().available < RESERVE * MIB:
                raise RuntimeError("Worker RAM reserve exhausted")
            await asyncio.sleep(.5)
    finally:
        if not task.done():
            task.cancel()
        completed, = await asyncio.gather(task, return_exceptions=True)
        if isinstance(completed, Session):
            await completed.close()



def check_experimental(p, entry):
    if entry and not entry["experts"]:
        raise ValueError("InferSSD требует GGUF MoE")
    if p["rpc"] or p["split"]:
        raise ValueError("Экспериментальная сборка не поддерживает RPC")
    if p["load_mode"] != "auto" or p["lazy_mode"] != "auto" or p["cpu_moe"] or p["n_cpu_moe"] or p["moe_cache_mib"]:
        raise ValueError("У InferSSD отдельный кэш. Оставьте стандартные параметры MoE и загрузки в Auto")


def expert_facts(path):
    run = subprocess.run([str(EXPERIMENTAL), "--ssd-model-facts", path], cwd=EXPERIMENTAL.parent,
                         env=child_env(), timeout=90, capture_output=True, creationflags=HIDDEN)
    if run.returncode:
        raise ValueError("InferSSD: " + run.stderr[-400:].decode("utf8", "replace"))
    result = json.loads(run.stdout)
    if not result.get("experts", {}).get("count"):
        raise ValueError("Эксперты не найдены при проверке InferSSD")
    return result
