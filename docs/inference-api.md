# SwarmDesk inference API

JSON under /api. Same authentication as the main app. All sizes below use MiB.
GET /inference returns

```json
{
  "running":[{"id":"...", "profile_id":"default","pid":0,"active":0,"ctx":16384,"parallel":2,"tokens_per_second":0,"prompt_tokens":0,"output_tokens":0,"rss_mib":0}],
  "profiles":[{"id":"default","name":"Qwen","path":"D:/Qwen_Qwen3.5-4B-Q4_K_M.gguf","ctx":16384,"parallel":2,"gpu_layers":-1,"threads":6,"kv":"f16","reasoning":"off","reasoning_budget":-1,"temperature":0.3,"top_p":0.95,"top_k":40,"min_p":0.05,"repeat_penalty":1.0,"max_tokens":4096,"ram_mib":0,"vram_mib":0,"idle_sec":300,"load_mode":"auto","lazy_mode":"auto","cpu_moe":false,"n_cpu_moe":0,"moe_cache_mib":0,"moe_cache_cpu_share":0,"rpc":[],"split":[],"include_local":true}],
  "models":[{"name":"...","path":"...","size_mib":0,"architecture":"...","experts":0}],
  "directories":[],
  "hardware":{"cpu":"...","threads":0,"cpu_percent":0,"ram_total_mib":0,"ram_free_mib":0,"gpus":[{"name":"...","total_mib":0,"free_mib":0,"util_percent":0}]},
  "nodes":[{"id":"...","host":"127.0.0.1","port":22,"user":"","device":"CPU","state":"online","error":"","latency_ms":0,"mbps":0,"hardware":{}}],
  "probes":{"default":{"tools":true,"reasoning":false,"tokens_per_second":0}},
  "downloads":[{"id":"...","repo":"...","file":"...","received_mib":0,"size_mib":0,"state":"downloading","error":""}],
  "build":"b13171"
}
```

* POST /profiles with profile JSON creates or updates. Optional id. Required path on create. DELETE /profiles/{id}. POST /profiles/{id}/load, /stop, /probe.
* POST /models/scan {"path":"file or folder"} or {} for refresh. GET /models/hf?repo=org/name returns [{name,size_mib}]. POST /models/download {"repo":"org/name","file":"path.gguf"}. DELETE /models/download/{id} to cancel.
* POST /nodes {"host":"127.0.0.1","user":"","port":22,"device":"CPU"} creates local worker. Private LAN IP uses SSH to preinstalled worker. POST /nodes/{id}/connect or /disconnect. DELETE /nodes/{id}. GET /nodes/discover returns [{host,port,name}].
* rpc accepts node ids. split accepts weights in rpc order, local CUDA0 last if include_local. Empty for auto. 0 RAM or VRAM budget means automatic. -1 GPU layers means automatic. KV f16, q8_0 or q4_0. Reasoning on, off or auto. Load mode auto, mmap, none or dio. Lazy mode auto, on or off. CPU MoE applies only to expert models. GPU expert cache only with CPU experts. See [setup](inference.md).


### Additional fields

* In profile JSON, backend defaults to llama. inferssd selects the optional Windows CUDA fork. Set ssd_prefetch from 0 to 64 (default 4). This profile requires an MoE file, both loading modes on auto, and no RPC or stock expert options.
* For stable llama.cpp use moe_mode = auto or manual. Manual accepts cpu_moe, n_cpu_moe, moe_cache_mib and moe_cache_cpu_share. Automatic preserves the chosen KV type. Effective options appear in running[].budget for MoE.
* Set remote_node to the id of an online machine and path to an absolute GGUF path on that machine to host a separate model there. Keep rpc and split empty. SSH workers accept python = python or python3 and threads on creation.
* Status includes loading and errors maps keyed by profile id. Running entries also contain profile_ids (all compatible profiles), budget, backend, remote_node, prompt_tokens_seconds, context_peak_tokens, moe_cache_hits, moe_cache_misses and ssd_read_mib. Null metrics are unavailable. experimental indicates whether the optional executable exists.

* Stable MoE budget fields include requested moe_cache_mib and, when confirmed by the startup log, allocated_cache_mib and host_expert_mib. Sizes are rounded to expert slots. Live cache hit/miss counts on stable b13171 are unavailable from /metrics.
