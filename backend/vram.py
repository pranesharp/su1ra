"""VRAM-aware orchestrator eviction around diffusion / sub-agent calls.

The orchestrator model can be evicted from VRAM (keep_alive: 0) so a local
diffusion server — or a different local sub-agent model — can occupy the
volume. The tool loop already resumes the orchestrator on the next engine call
(the tool result is appended to `working` and the loop calls the engine again →
auto-reload), so nothing else is needed after the tool returns.

Setting `evict_orchestrator`:
  auto   (default) — evict only when orchestrator size + the incoming model's
                     size exceeds the VRAM budget
  always           — evict unconditionally for local servers
  never            — never evict

Setting `vram_budget_mb`: 0/absent = auto-detect total VRAM minus HEADROOM_MB.
Diffusion profiles carry an optional `vram_mb` (0 = unknown).

Remote/cloud endpoints are never evicted for — a cloud `openai_images` server
does not touch local VRAM.
"""
import ipaddress
import os
import re
import subprocess
import time
from urllib.parse import urlparse

import store

EVICT_MODES = ("auto", "always", "never")
DEFAULT_EVICT_MODE = "auto"
HEADROOM_MB = 1024
MAX_BUDGET_MB = 1024 * 1024  # 1 TB — a sanity cap, not a real limit
MAX_PROFILE_VRAM_MB = 1024 * 1024

_TOTAL_VRAM = {"value": None}


def clean_evict_mode(raw):
    """Validate evict_orchestrator (PATCH /api/settings). Raises ValueError
    with a teaching message; returns the canonical lowercase mode."""
    v = str(raw or "").strip().lower()
    if v not in EVICT_MODES:
        raise ValueError(
            f"evict_orchestrator must be one of {' | '.join(EVICT_MODES)} (got {v or 'empty'!r})"
        )
    return v


def evict_mode():
    """The persisted evict_orchestrator setting (junk degrades to auto)."""
    try:
        return clean_evict_mode(store.get_setting("evict_orchestrator") or DEFAULT_EVICT_MODE)
    except ValueError:
        return DEFAULT_EVICT_MODE


def clean_budget_mb(raw):
    """Validate vram_budget_mb: 0 (auto) .. MAX_BUDGET_MB. Raises ValueError."""
    try:
        v = int(round(float(raw)))
    except (TypeError, ValueError):
        raise ValueError(f"vram_budget_mb must be a number of MB (got {raw!r})")
    if v < 0 or v > MAX_BUDGET_MB:
        raise ValueError(f"vram_budget_mb must be between 0 and {MAX_BUDGET_MB} (0 = auto-detect)")
    return v


def vram_budget_mb():
    """The persisted vram_budget_mb setting (0 = auto-detect; junk → 0)."""
    raw = store.get_setting("vram_budget_mb")
    if raw in (None, ""):
        return 0
    try:
        return clean_budget_mb(raw)
    except ValueError:
        return 0


def total_vram_mb():
    """Total GPU VRAM in MB from nvidia-smi, cached for the process. 0 when it
    cannot be determined (no NVIDIA GPU, no driver, non-Windows/Linux box)."""
    if _TOTAL_VRAM["value"] is not None:
        return _TOTAL_VRAM["value"]
    total = 0
    try:
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, **kwargs,
        )
        if out.returncode == 0:
            for line in (out.stdout or "").splitlines():
                m = re.match(r"\s*(\d+)", line)
                if m:
                    total += int(m.group(1))
    except Exception:
        total = 0
    _TOTAL_VRAM["value"] = total
    return total


def effective_budget_mb():
    """The budget the auto mode compares against: the explicit setting, else
    total VRAM minus HEADROOM_MB (0 when VRAM is unknown)."""
    explicit = vram_budget_mb()
    if explicit:
        return explicit
    total = total_vram_mb()
    if not total:
        return 0
    return max(0, total - HEADROOM_MB)


def is_local_url(url):
    """True when `url` points at this machine or the LAN (localhost, loopback,
    0.0.0.0, private ranges, a bare hostname / *.local / *.lan). An empty URL
    is treated as local — the normal case is a local server on the default
    port. Cloud endpoints (any public host) are not local."""
    raw = str(url or "").strip()
    if not raw:
        return True
    try:
        host = (urlparse(raw if "//" in raw else f"//{raw}").hostname or "").strip().lower()
    except Exception:
        return False
    if not host:
        return True
    if host in ("localhost", "::1", "0.0.0.0", "[::1]"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_private or ip.is_unspecified
    except ValueError:
        pass
    # a bare hostname (no dot) or a LAN suffix is this machine / the LAN
    return "." not in host or host.endswith((".local", ".lan", ".internal", ".home.arpa"))


def engine_is_local(engine):
    """True when an engine object talks to a local/LAN server. Ollama native
    uses the ollama_url setting; OpenAICompat carries its own base_url."""
    if engine is None:
        return True
    base = getattr(engine, "base_url", None)
    if base:
        return is_local_url(base)
    return is_local_url(store.get_setting("ollama_url") or "http://127.0.0.1:11434")


def _gguf_mb_for(model):
    """Best-effort size of a local GGUF whose filename matches `model`, in MB.
    0 when nothing matches (an Ollama blob or a remote model)."""
    name = str(model or "").strip().lower()
    if not name:
        return 0
    try:
        import launch_profiles
        stem = re.sub(r"\.gguf$", "", name)
        best = 0
        for p in launch_profiles._all_ggufs():
            try:
                pname = os.path.basename(p).lower()
                if stem and stem in pname:
                    best = max(best, os.path.getsize(p) // (1024 * 1024))
            except OSError:
                continue
        return best
    except Exception:
        return 0


def orchestrator_size_mb(model):
    """Rough VRAM footprint of the orchestrator model in MB: the matching GGUF
    file size when one is found, else 0 (unknown)."""
    return _gguf_mb_for(model)


def decide(mode, *, local=True, budget_mb=0, orchestrator_mb=0, incoming_mb=0):
    """The eviction decision. Returns (should_evict, reason) — reason is a
    short human-readable string used in the tool row / harness assertions."""
    if mode == "never":
        return False, "evict_orchestrator=never"
    if not local:
        return False, "remote server — no local VRAM involved"
    if mode == "always":
        return True, "evict_orchestrator=always"
    if not budget_mb:
        return False, "no VRAM budget known (set vram_budget_mb)"
    need = int(orchestrator_mb or 0) + int(incoming_mb or 0)
    if need > budget_mb:
        return True, f"{need} MB > budget {budget_mb} MB"
    return False, f"{need} MB fits budget {budget_mb} MB"


async def evict(model, engine=None):
    """Unload `model` through the engine's unload verb (keep_alive: 0 for
    Ollama). Returns {ok, model, freed_mb, error?}. Never raises."""
    name = str(model or "").strip()
    out = {"ok": False, "model": name, "freed_mb": 0}
    if not name:
        out["error"] = "no model name"
        return out
    freed = orchestrator_size_mb(name)
    try:
        caps = engine.verb_caps() if engine is not None and hasattr(engine, "verb_caps") else {}
        if caps.get("unload"):
            ok = await engine.unload(name)
        else:
            import ollama
            ok = await ollama.unload_model(name)
        out["ok"] = bool(ok)
        out["freed_mb"] = freed
        if not ok:
            out["error"] = "the server did not accept the unload"
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def _note(res):
    """The tool-row suffix for a successful eviction ('' otherwise)."""
    if not res.get("ok"):
        return ""
    freed = int(res.get("freed_mb") or 0)
    return f" · orchestrator evicted (~{freed} MB)" if freed else " · orchestrator evicted"


async def evict_for_diffusion(profile, ctx):
    """Evict the orchestrator before a diffusion call when the profile is a
    local server and the setting/budget says so. Returns the tool-row note
    ('' when nothing was evicted). Never raises."""
    try:
        mode = evict_mode()
        if mode == "never":
            return ""
        base = (profile or {}).get("base_url") or ""
        if not is_local_url(base):
            return ""
        ok, _reason = decide(
            mode,
            local=True,
            budget_mb=effective_budget_mb(),
            orchestrator_mb=orchestrator_size_mb(getattr(ctx, "model", "")),
            incoming_mb=int((profile or {}).get("vram_mb") or 0),
        )
        if not ok:
            return ""
        return _note(await evict(getattr(ctx, "model", ""), getattr(ctx, "engine", None)))
    except Exception:
        return ""


async def evict_for_subagent(ctx, sub_engine, sub_model):
    """Evict the orchestrator before a sub-agent run when the sub-agent uses
    the SAME local engine with a DIFFERENT model. Returns the note ('' when
    nothing was evicted). Never raises."""
    try:
        mode = evict_mode()
        if mode == "never":
            return ""
        parent_model = str(getattr(ctx, "model", "") or "")
        sub_model = str(sub_model or "")
        if not sub_model or sub_model == parent_model:
            return ""
        if sub_engine is not getattr(ctx, "engine", None):
            return ""
        if not engine_is_local(sub_engine):
            return ""
        ok, _reason = decide(
            mode,
            local=True,
            budget_mb=effective_budget_mb(),
            orchestrator_mb=orchestrator_size_mb(parent_model),
            incoming_mb=orchestrator_size_mb(sub_model),
        )
        if not ok:
            return ""
        return _note(await evict(parent_model, sub_engine))
    except Exception:
        return ""
