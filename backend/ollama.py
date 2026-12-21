import asyncio
import atexit
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import httpx

import runner
from store import get_setting

DEFAULT_URL = "http://localhost:11434"


def base_url():
    url = get_setting("ollama_url") or os.environ.get("OLLAMA_URL") or DEFAULT_URL
    return url.rstrip("/")


def engine_env():
    """Extra env for a server Su1ra spawns, from the `engine` setting.

    - auto/gpu: two independent hard switches (settings engine_vulkan /
      engine_igpu — on -> "1", off -> "0"), because stock 0.40.x defaults
      betray both sides: Vulkan runner libs are loaded by DEFAULT (unchecked
      would silently stay on) while Vulkan iGPUs are DENIED by default
      (discover.integratedGPUAllowedByDefault allows only CUDA + whitelisted
      ROCm GFX), so the old unconditional OLLAMA_IGPU_ENABLE=1 in gpu mode
      invited an integrated GPU to take the model away from a discrete card
      (RX 580 + Arrow-Lake iGPU case, 2026-10-19). Ticked = eligible, unticked
      = excluded. cpu: hide every GPU backend -> CPU inference.
    """
    engine = (get_setting("engine") or "auto").strip().lower()
    if engine == "cpu":
        return {
            "CUDA_VISIBLE_DEVICES": "-1",
            "HIP_VISIBLE_DEVICES": "-1",
            "ROCR_VISIBLE_DEVICES": "-1",
            "OLLAMA_VULKAN": "0",
            "GGML_VK_VISIBLE_DEVICES": "-1",
        }
    env = {
        "OLLAMA_VULKAN": "1" if get_setting("engine_vulkan") == "1" else "0",
        "OLLAMA_IGPU_ENABLE": "1" if get_setting("engine_igpu") == "1" else "0",
    }
    # user-saved startup flags for the ollama engine: KEY=VALUE pairs become
    # env vars for the spawned server (e.g. OLLAMA_FLASH_ATTENTION=1,
    # OLLAMA_KV_CACHE_TYPE=q8_0); bare words are ignored
    for tok in (get_setting("launch_flags_ollama") or "").split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            if k.strip():
                env[k.strip()] = v.strip()
    return env


def _run_capture(cmd, timeout=8):
    try:
        # Windowed parent, console children: without CREATE_NO_WINDOW each probe
        # (nvidia-smi, powershell, ...) would flash a terminal window.
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout,
                              **runner.child_spawn_kwargs())
        if proc.returncode == 0:
            return proc.stdout.decode(errors="replace")
    except Exception:
        pass
    return ""


def detect_gpus():
    """Best-effort GPU discovery for the settings UI. Never raises."""
    info = {"nvidia": False, "nvidia_names": [], "vulkan": False, "intel": "", "amd": ""}
    candidates = [["nvidia-smi", "-L"]]
    if os.name == "nt":
        candidates.append([r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe", "-L"])
    for cmd in candidates:
        names = [line.strip() for line in _run_capture(cmd).splitlines() if "GPU" in line]
        if names:
            info["nvidia"] = True
            info["nvidia_names"] = names
            break
    try:
        import ctypes.util

        info["vulkan"] = (
            ctypes.util.find_library("vulkan-1" if os.name == "nt" else "vulkan") is not None
        )
    except Exception:
        pass
    names = []
    if os.name == "nt":
        out = _run_capture(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name",
            ],
            timeout=12,
        )
        names = [line.strip() for line in out.splitlines() if line.strip()]
    else:
        out = _run_capture(["sh", "-c", "lspci 2>/dev/null | grep -iE 'vga|3d|display'"])
        names = [line.strip() for line in out.splitlines() if line.strip()]
    for name in names:
        low = name.lower()
        if "intel" in low and not info["intel"]:
            info["intel"] = name
        if ("amd" in low or "radeon" in low) and not info["amd"]:
            info["amd"] = name
    return info


def has_spawned():
    return _spawned_proc is not None and _spawned_proc.poll() is None


_capabilities_cache = {}
_ctx_cache = {}
_spawned_proc = None
_job = None


def _assign_kill_on_close(proc):
    """Windows: put a spawned `ollama serve` in a kill-on-close Job.

    `ollama serve` forks llama-server.exe workers (one per loaded model,
    gigabytes of RAM). Terminating the parent orphans them — they survive
    Su1ra exits and crashes alike. With KILL_ON_JOB_CLOSE the OS reaps the
    whole tree whenever this backend process ends, for any reason.
    Best-effort: never raises.
    """
    if os.name != "nt":
        return
    try:
        import ctypes

        # Exact JOBOBJECT_EXTENDED_LIMIT_INFORMATION layout (x64 default
        # packing: Basic 64 + IoInfo 48 + 4x8 = 144; verified against the
        # OS — SetInformation rejects anything else).
        class _BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32),
            ]

        class _IoCounters(ctypes.Structure):
            _fields_ = [(f"f{i}", ctypes.c_ulonglong) for i in range(6)]

        class _ExtLimit(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BasicLimit),
                ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        assert ctypes.sizeof(_ExtLimit) == 144, ctypes.sizeof(_ExtLimit)
        kernel32 = ctypes.windll.kernel32
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return
        info = _ExtLimit()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(
            job, 9, ctypes.byref(info), ctypes.sizeof(info)  # JobObjectExtendedLimitInformation
        ):
            kernel32.CloseHandle(job)
            return
        if not kernel32.AssignProcessToJobObject(job, int(proc._handle)):
            kernel32.CloseHandle(job)
            return
        global _job
        _job = job  # keep the handle open for backend lifetime
        print("[su1ra] ollama in kill-on-close job", flush=True)
    except Exception as exc:
        print(f"[su1ra] job assign skipped: {exc}", flush=True)


def _reap_children(parent_pid):
    """Best-effort: kill llama-server/ollama processes parented to pid.

    Belt & braces behind the Job object — covers the case where the parent
    refuses terminate() but the backend itself keeps running. Scoped by
    parent PID: never touches a foreign server's workers.
    """
    try:
        if os.name == "nt":
            out = _run_capture(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_Process -Filter "
                    f"\"ParentProcessId={int(parent_pid)}\" | "
                    "Where-Object { $_.Name -in @('llama-server.exe','ollama.exe') } | "
                    "Select-Object -ExpandProperty ProcessId",
                ],
                timeout=15,
            )
            for line in out.splitlines():
                line = line.strip()
                if line.isdigit():
                    subprocess.run(["taskkill", "/F", "/PID", line], capture_output=True)
        else:
            import signal

            try:
                os.killpg(int(parent_pid), signal.SIGTERM)
                time.sleep(1)
            except Exception:
                pass
            try:
                os.killpg(int(parent_pid), signal.SIGKILL)
            except Exception:
                pass
    except Exception:
        pass


async def model_supports_tools(model):
    if model in _capabilities_cache:
        return _capabilities_cache[model]
    base = base_url()
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(f"{base}/api/show", json={"model": model})
            resp.raise_for_status()
            caps = resp.json().get("capabilities") or []
    except Exception:
        return False
    supported = "tools" in caps
    _capabilities_cache[model] = supported
    return supported


_vision_cache = {}


async def model_supports_vision(model):
    if model in _vision_cache:
        return _vision_cache[model]
    base = base_url()
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(f"{base}/api/show", json={"model": model})
            resp.raise_for_status()
            caps = resp.json().get("capabilities") or []
    except Exception:
        return False
    supported = "vision" in caps
    _vision_cache[model] = supported
    return supported


_think_cache = {}


async def model_supports_think(model):
    """True when the model's chat template can honor Ollama's `think` toggle.

    `think` is implemented in the MODEL'S TEMPLATE (the `{{ if .Think }}`
    construct — the qwen3 family has it). GGUF-only imports whose template is
    bare (e.g. `{{ .Prompt }}`) silently IGNORE the request value, so think:off
    cannot stop their reasoning — it comes out as a plain ' thinking' preamble
    in the content channel. Callers use this to log the gap (there is no
    request-level lever for those models).
    """
    if model in _think_cache:
        return _think_cache[model]
    base = base_url()
    template = ""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(f"{base}/api/show", json={"model": model})
            resp.raise_for_status()
            template = resp.json().get("template") or ""
    except Exception:
        return False
    supported = ".Think" in template
    _think_cache[model] = supported
    return supported


def models_dir():
    candidates = []
    if os.environ.get("OLLAMA_MODELS"):
        candidates.append(Path(os.environ["OLLAMA_MODELS"]))
    candidates.append(Path.home() / ".ollama" / "models")
    candidates.append(Path.home() / ".local" / "share" / "ollama" / "models")
    if os.environ.get("LOCALAPPDATA"):
        candidates.append(Path(os.environ["LOCALAPPDATA"]) / "Ollama" / "models")
    for c in candidates:
        if c.is_dir():
            return c
    return Path.home() / ".local" / "share" / "ollama" / "models"


async def disk_free():
    try:
        return shutil.disk_usage(str(models_dir())).free
    except Exception:
        return 0


async def model_context_length(model):
    if model in _ctx_cache:
        return _ctx_cache[model]
    base = base_url()
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(f"{base}/api/show", json={"model": model})
            resp.raise_for_status()
            info = resp.json().get("model_info") or {}
            ctx = 0
            for key, value in info.items():
                if key.endswith(".context_length") and isinstance(value, int):
                    ctx = max(ctx, value)
    except Exception:
        return 0
    _ctx_cache[model] = ctx
    return ctx


async def loaded_context_length(model):
    base = base_url()
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{base}/api/ps")
            resp.raise_for_status()
            for m in resp.json().get("models") or []:
                if m.get("name") == model or m.get("model") == model:
                    value = m.get("context_length")
                    return value if isinstance(value, int) else 0
    except Exception:
        return 0
    return 0


async def unload_model(model):
    """Drop a loaded model from the server (free its memory).

    Best-effort: a minimal 1-token chat with keep_alive 0 is used because it
    validates on every Ollama version (unlike promptless bodies), then the
    server unloads the model right after. Returns True when the server
    accepted the unload.
    """
    if not model:
        return False
    base = base_url()
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f"{base}/api/chat",
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": " "}],
                    "stream": False,
                    "keep_alive": 0,
                    "think": False,
                    "options": {"num_predict": 1},
                },
            )
            return resp.status_code == 200
    except Exception:
        return False


async def server_status():
    base = base_url()
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{base}/api/version")
            resp.raise_for_status()
            return {"ok": True, "version": resp.json().get("version"), "url": base}
    except Exception:
        return {"ok": False, "version": None, "url": base}


def find_binary():
    import sys

    app_root = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent.parent
    )
    for sub in ("ollama", "ollama/bin"):
        for name in ("ollama.exe", "ollama"):
            p = app_root / sub / name
            if p.exists():
                return str(p)
    found = shutil.which("ollama")
    if found:
        return found
    for candidate in ("/usr/local/bin/ollama", "/usr/bin/ollama"):
        if Path(candidate).exists():
            return candidate
    return None


async def ensure_running():
    base = base_url()
    if (await server_status())["ok"]:
        return {"ok": True, "started": False, "url": base}
    binary = find_binary()
    if not binary:
        return {"ok": False, "error": "ollama binary not found — install ollama or add it to PATH"}
    global _spawned_proc
    _spawned_proc = subprocess.Popen(
        [binary, "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=(os.name != "nt"),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        env={**os.environ, **engine_env()},
    )
    _assign_kill_on_close(_spawned_proc)
    for _ in range(120):
        if (await server_status())["ok"]:
            return {"ok": True, "started": True, "url": base}
        await asyncio.sleep(0.5)
    return {"ok": False, "error": f"ollama did not come up at {base} within 60s"}


def stop_spawned():
    """Stop the ollama server, but ONLY if this backend spawned it.

    Never touches a server the user was already running. Returns True
    when a spawned process was actually stopped.
    """
    global _spawned_proc
    proc, _spawned_proc = _spawned_proc, None
    if proc is None or proc.poll() is not None:
        return False
    pid = proc.pid
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    # The parent is down but its llama-server workers may linger —
    # reap by parent PID (scoped; never touches a foreign server).
    _reap_children(pid)
    return True


def _stop_spawned_quiet():
    try:
        stop_spawned()
    except Exception:
        pass


atexit.register(_stop_spawned_quiet)


async def list_models():
    base = base_url()
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{base}/api/tags")
            resp.raise_for_status()
            return [
                {"name": m["name"], "size": m.get("size"), "details": m.get("details", {})}
                for m in resp.json().get("models", [])
            ]
    except Exception:
        return []


def normalize_think_param(think):
    """-> None | bool | "low" | "medium" | "high" for the Ollama payload.

    off -> false · on/ultra -> true (uncapped) · low/med/medium/high -> the
    level string (only level-honoring templates budget it; a bool-only
    template treats the string as truthy = plain on). auto/empty -> None
    (the field is omitted, model default)."""
    if think is None:
        return None
    if isinstance(think, bool):
        return think
    text = str(think).strip().lower()
    if text in ("", "auto", "default", "none"):
        return None
    if text in ("off", "false", "0"):
        return False
    if text in ("on", "true", "1", "ultra", "max"):
        return True
    if text == "med":
        return "medium"
    if text in ("low", "medium", "high"):
        return text
    return None


def friendly_load_error(text):
    """Map fatal llama-server load failures to an actionable message.

    Returns the friendly string, or None when the error should pass through
    verbatim (genuine server/config errors the user should see raw).
    """
    low = text.lower()
    if any(k in low for k in ("killed", "out of memory", "out-of-memory", "oom", "cannot allocate", "not enough memory")):
        return "model too large for this machine's memory — try a smaller variant, a lower quant, or reduce context length"
    if any(k in low for k in ("startup failed", "failed to initialize", "failed to create")):
        return "ollama couldn't start the model on this machine — usually out of memory: close other apps, lower the context length, or try a smaller model"
    return None


def chat_payload(model, messages, system_prompt="", temperature=0.7, num_ctx=0, tools=None, think=None, keep_alive="30m", max_tokens=0):
    """The /api/chat request body for stream_chat — factored out pure so the
    harness can assert on it (keep_alive, think mapping, num_ctx)."""
    payload_messages = (
        [{"role": "system", "content": system_prompt}] if system_prompt.strip() else []
    ) + messages
    options = {"temperature": temperature}
    if num_ctx and num_ctx > 0:
        options["num_ctx"] = num_ctx
    if max_tokens and max_tokens > 0:
        options["num_predict"] = int(max_tokens)
    payload = {
        "model": model,
        "messages": payload_messages,
        "stream": True,
        "options": options,
        # Stay resident across a build session: the default 5m idle unload
        # means every turn after a >5min think/read pays a full model reload
        # from disk. Mode switches still evict explicitly (unloadInBackground).
        "keep_alive": keep_alive,
    }
    think_param = normalize_think_param(think)
    if think_param is not None:
        payload["think"] = think_param
    if tools:
        payload["tools"] = tools
    return payload


async def stream_chat(model, messages, system_prompt="", temperature=0.7, num_ctx=0, tools=None, think=None, max_tokens=0):
    base = base_url()
    payload = chat_payload(model, messages, system_prompt, temperature, num_ctx, tools, think, max_tokens=max_tokens)
    t0 = time.perf_counter()
    ttft = None
    t_first_content = None
    think_start = None
    think_end = None
    think_tokens = 0
    output_tokens = 0
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=5.0)) as client:
            async with client.stream("POST", f"{base}/api/chat", json=payload) as resp:
                if resp.status_code != 200:
                    body = (await resp.aread()).decode(errors="replace")[:300]
                    friendly = friendly_load_error(body)
                    if friendly:
                        yield {"error": friendly}
                    else:
                        yield {"error": f"Ollama returned {resp.status_code}: {body}"}
                    return
                saw_thinking = False
                async for line in resp.aiter_lines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if "error" in obj:
                        friendly = friendly_load_error(obj["error"])
                        yield {"error": friendly or obj["error"]}
                        return
                    msg = obj.get("message") or {}
                    tool_calls = msg.get("tool_calls") or []
                    if tool_calls:
                        yield {"tool_calls": tool_calls}
                    thinking = msg.get("thinking") or ""
                    content = msg.get("content") or ""
                    now = time.perf_counter()
                    if ttft is None and (thinking or content):
                        ttft = now - t0
                    if thinking:
                        if not saw_thinking:
                            saw_thinking = True
                            yield {"delta": "<think>\n"}
                        think_tokens += 1
                        if think_start is None:
                            think_start = now
                        yield {"delta": thinking}
                    if content:
                        if saw_thinking:
                            if think_end is None:
                                think_end = now
                            saw_thinking = False
                            yield {"delta": "\n</think>\n\n"}
                        output_tokens += 1
                        if t_first_content is None:
                            t_first_content = now
                        yield {"delta": content}
                    if obj.get("done"):
                        if saw_thinking:
                            yield {"delta": "\n</think>"}
                        prompt_count = obj.get("prompt_eval_count") or 0
                        prompt_dur = obj.get("prompt_eval_duration") or 0
                        eval_count = obj.get("eval_count") or 0
                        eval_dur = obj.get("eval_duration") or 0
                        output_span = now - t_first_content if t_first_content else 0
                        ctx_window = num_ctx if num_ctx and num_ctx > 0 else await loaded_context_length(model)
                        stats = {
                            "model": model,
                            "prompt_tokens": prompt_count,
                            "num_ctx": ctx_window,
                            "prompt_tps": round(prompt_count / (prompt_dur / 1e9), 1) if prompt_count and prompt_dur else None,
                            "ttft": round(ttft, 2) if ttft is not None else None,
                            "think_tokens": think_tokens,
                            "think_tps": round(think_tokens / (think_end - think_start), 1) if think_tokens and think_start and think_end else None,
                            "think_time": round(think_end - think_start, 2) if think_start and think_end else None,
                            "output_tokens": output_tokens,
                            "output_tps": round(output_tokens / output_span, 1) if output_tokens and output_span > 0 else None,
                            "total_time": round(now - t0, 2),
                            "eval_count": eval_count,
                            "eval_tps": round(eval_count / (eval_dur / 1e9), 1) if eval_count and eval_dur else None,
                        }
                        yield {"stats": stats}
                        yield {"done": True, "eval_count": eval_count}
                        return
    except httpx.HTTPError as exc:
        yield {"error": f"Cannot reach Ollama server at {base} ({exc.__class__.__name__})"}
