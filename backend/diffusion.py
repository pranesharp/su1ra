"""Diffusion server integration (Phase 0): profiles + the openai_images adapter.

A diffusion profile is a user-configured image-generation server:

  {label, kind, base_url, model?, workflow?, api_key?, description?}

kind ∈ openai_images | a1111 | comfy — only `openai_images` is implemented in
Phase 0; the a1111 and comfy adapters raise a clear "not implemented yet"
error until a later phase.

The generate_image tool (agent_loop.execute_tool) resolves a profile, calls
diffusion.generate_image(...) -> image bytes, and stores the result as a chat
attachment. No model-supplied URL ever reaches the network: the only host
contacted is the profile's base_url (user-configured; localhost is the normal
case, so there is no SSRF guard here — the profile URL is the trust boundary).

Profile helpers mirror the sub-agent profile pattern in agent_loop.py:
clean_diffusion_profiles / load_diffusion_profiles / resolve_diffusion_profile
/ diffusion_profiles_text / inject_diffusion_profiles.
"""
import base64
import json
import struct
import time

import httpx

import store

DIFFUSION_KINDS = ("openai_images", "a1111", "comfy")
MAX_PROFILES = 20
MAX_LABEL_CHARS = 40
MAX_DESC_CHARS = 200
MAX_URL_CHARS = 500
MAX_MODEL_CHARS = 200
MAX_WORKFLOW_CHARS = 20000
MAX_API_KEY_CHARS = 500
MAX_VRAM_MB = 1024 * 1024
MAX_PROMPT_CHARS = 4000
MAX_NEGATIVE_CHARS = 2000
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MIN_SIZE = 64
MAX_SIZE = 2048
DEFAULT_SIZE = 1024
MIN_STEPS = 1
MAX_STEPS = 100
MIN_CFG = 0.0
MAX_CFG = 30.0
DEFAULT_TIMEOUT = 180.0
MAX_TIMEOUT = 3600.0
PROBE_TIMEOUT = 5.0
MAX_SAMPLER_CHARS = 60
MAX_SCHEDULER_CHARS = 60


class DiffusionError(Exception):
    """A generation failure with a message the model/user can act on."""


def _clean_base_url(raw):
    v = str(raw or "").strip()
    if v and not v.lower().startswith(("http://", "https://")):
        raise ValueError(f"base_url must be an http(s) URL (got {v[:60]!r})")
    return v[:MAX_URL_CHARS]


def _clean_vram_mb(raw):
    """Optional per-profile VRAM footprint in MB (0/absent = unknown)."""
    if raw in (None, ""):
        return 0
    try:
        v = int(round(float(raw)))
    except (TypeError, ValueError):
        raise ValueError(f"vram_mb must be a number of MB (got {raw!r})")
    if v < 0 or v > MAX_VRAM_MB:
        raise ValueError(f"vram_mb must be between 0 and {MAX_VRAM_MB} (0 = unknown)")
    return v


def _clean_timeout_s(raw):
    """Optional per-profile generation timeout in seconds (0/absent = the
    default 180s). A slow local GPU can take many minutes per image — the
    profile can raise the budget up to MAX_TIMEOUT (1 hour)."""
    if raw in (None, ""):
        return 0
    try:
        v = int(round(float(raw)))
    except (TypeError, ValueError):
        raise ValueError(f"timeout_s must be a number of seconds (got {raw!r})")
    if v < 0 or v > MAX_TIMEOUT:
        raise ValueError(f"timeout_s must be between 0 and {int(MAX_TIMEOUT)} (0 = default {int(DEFAULT_TIMEOUT)}s)")
    return v


def _clean_steps(raw):
    """Optional per-profile sampling steps (0/absent = the server default).
    Sent as `steps` in the images/generations body when the model does not
    pass its own."""
    if raw in (None, ""):
        return 0
    try:
        v = int(round(float(raw)))
    except (TypeError, ValueError):
        raise ValueError(f"steps must be a number (got {raw!r})")
    if v < 0 or v > MAX_STEPS:
        raise ValueError(f"steps must be between 0 and {MAX_STEPS} (0 = server default)")
    return v


def _clean_sampler(raw):
    """Optional per-profile sampler name (e.g. 'euler', 'dpmpp_2m'). Empty =
    the server default. Sent as `sampler` in the images/generations body."""
    v = str(raw or "").strip()
    if not v:
        return ""
    if len(v) > MAX_SAMPLER_CHARS:
        raise ValueError(f"sampler is too long ({len(v)} chars — max {MAX_SAMPLER_CHARS})")
    return v


def _clean_scheduler(raw):
    """Optional per-profile scheduler name (e.g. 'karras', 'uni_pc'). Empty =
    the server default. Sent as `scheduler` in the images/generations body."""
    v = str(raw or "").strip()
    if not v:
        return ""
    if len(v) > MAX_SCHEDULER_CHARS:
        raise ValueError(f"scheduler is too long ({len(v)} chars — max {MAX_SCHEDULER_CHARS})")
    return v


def clean_diffusion_profiles(raw):
    """Validate a diffusion_profiles list (PATCH /api/settings). Raises
    ValueError with a teaching message; returns the cleaned list.
    Each profile: {label, kind, base_url, model, workflow, api_key,
    description} — label is required, unique (case-insensitive), capped;
    kind must be one of DIFFUSION_KINDS; base_url may be empty (the call
    then fails with a teaching error naming the profile)."""
    if not isinstance(raw, list):
        raise ValueError("diffusion_profiles must be a list of {label, kind, base_url, model, workflow, api_key, description}")
    if len(raw) > MAX_PROFILES:
        raise ValueError(f"too many diffusion profiles (max {MAX_PROFILES})")
    seen = set()
    clean = []
    for p in raw:
        if not isinstance(p, dict):
            raise ValueError("each diffusion profile must be an object")
        label = str(p.get("label") or "").strip()
        if not label:
            raise ValueError("diffusion profiles need a label (the orchestrator reads it)")
        label = label[:MAX_LABEL_CHARS]
        key = label.lower()
        if key in seen:
            raise ValueError(f"duplicate diffusion profile label: {label}")
        seen.add(key)
        kind = str(p.get("kind") or "").strip().lower()
        if kind not in DIFFUSION_KINDS:
            raise ValueError(
                f"profile {label!r} kind must be one of {' | '.join(DIFFUSION_KINDS)} (got {kind or 'empty'!r})"
            )
        try:
            base_url = _clean_base_url(p.get("base_url"))
        except ValueError as exc:
            raise ValueError(f"profile {label!r}: {exc}")
        try:
            vram_mb = _clean_vram_mb(p.get("vram_mb"))
        except ValueError as exc:
            raise ValueError(f"profile {label!r}: {exc}")
        try:
            timeout_s = _clean_timeout_s(p.get("timeout_s"))
        except ValueError as exc:
            raise ValueError(f"profile {label!r}: {exc}")
        try:
            steps = _clean_steps(p.get("steps"))
        except ValueError as exc:
            raise ValueError(f"profile {label!r}: {exc}")
        try:
            sampler = _clean_sampler(p.get("sampler"))
        except ValueError as exc:
            raise ValueError(f"profile {label!r}: {exc}")
        try:
            scheduler = _clean_scheduler(p.get("scheduler"))
        except ValueError as exc:
            raise ValueError(f"profile {label!r}: {exc}")
        clean.append({
            "label": label,
            "kind": kind,
            "base_url": base_url,
            "model": str(p.get("model") or "").strip()[:MAX_MODEL_CHARS],
            "workflow": str(p.get("workflow") or "").strip()[:MAX_WORKFLOW_CHARS],
            "api_key": str(p.get("api_key") or "").strip()[:MAX_API_KEY_CHARS],
            "vram_mb": vram_mb,
            "timeout_s": timeout_s,
            "steps": steps,
            "sampler": sampler,
            "scheduler": scheduler,
            "description": str(p.get("description") or "").strip()[:MAX_DESC_CHARS],
        })
    return clean


def load_diffusion_profiles():
    """The persisted diffusion_profiles setting as a cleaned list (junk
    dropped, never raises — a corrupt setting degrades to no profiles)."""
    raw = store.get_setting("diffusion_profiles")
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    try:
        return clean_diffusion_profiles(parsed)
    except ValueError:
        return []


def resolve_diffusion_profile(arguments):
    """Pick the profile for one generate_image call. An explicit `profile`
    arg is matched case-insensitively; with no arg a single configured
    profile is used automatically, while several profiles require the arg.
    Raises ValueError with a teaching message listing the labels."""
    raw = arguments.get("profile")
    profiles = load_diffusion_profiles()
    if isinstance(raw, str) and raw.strip():
        want = raw.strip().lower()
        for p in profiles:
            if p["label"].lower() == want:
                return p
        labels = ", ".join(p["label"] for p in profiles) or "none configured"
        raise ValueError(f"no diffusion profile named {raw.strip()!r} — available: {labels}")
    if not profiles:
        raise ValueError(
            "no diffusion profiles configured — add one in Settings → Diffusion profiles "
            "(label, kind, base_url)"
        )
    if len(profiles) == 1:
        return profiles[0]
    labels = ", ".join(p["label"] for p in profiles)
    raise ValueError(f"multiple diffusion profiles configured — pass profile='<label>' to pick one: {labels}")


def diffusion_profiles_text():
    """One-line-per-profile listing for the orchestrator (tool description +
    directive). Empty string when no profiles are configured."""
    profiles = load_diffusion_profiles()
    if not profiles:
        return ""
    lines = ["Configured diffusion profiles — pass profile='<label>' to generate_image to use one:"]
    for p in profiles:
        bits = []
        if p.get("description"):
            bits.append(p["description"])
        bits.append(f"kind: {p['kind']}")
        bits.append(f"server: {p['base_url'] or 'no base_url set'}")
        if p.get("model"):
            bits.append(f"model: {p['model']}")
        if p.get("vram_mb"):
            bits.append(f"vram: {p['vram_mb']} MB")
        if p.get("timeout_s"):
            bits.append(f"timeout: {p['timeout_s']}s")
        if p.get("steps"):
            bits.append(f"steps: {p['steps']}")
        if p.get("sampler"):
            bits.append(f"sampler: {p['sampler']}")
        if p.get("scheduler"):
            bits.append(f"scheduler: {p['scheduler']}")
        lines.append(f"- {p['label']} — " + " · ".join(bits))
    return "\n".join(lines)


def inject_diffusion_profiles(tools):
    """Return a copy of the tool list with the generate_image description
    enriched with the configured profiles (TOOLS itself is never mutated)."""
    text = diffusion_profiles_text()
    if not text or not tools:
        return tools
    out = []
    for t in tools:
        fn = t.get("function") or {}
        if fn.get("name") == "generate_image":
            t = {**t, "function": {**fn, "description": fn.get("description", "") + "\n\n" + text}}
        out.append(t)
    return out


def _clamp(value, lo, hi, default):
    try:
        v = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def _clamp_float(value, lo, hi):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v != v:  # NaN
        return None
    return max(lo, min(hi, v))


def _fmt_size(n):
    return f"{n // (1024 * 1024)} MB" if n >= 1024 * 1024 else f"{n} bytes"


def _sniff_image(data):
    """(mime, ext, width, height) from the image bytes. width/height are 0
    when the format's header does not carry them (only PNG is parsed)."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        w = h = 0
        if len(data) >= 24 and data[12:16] == b"IHDR":
            w, h = struct.unpack(">II", data[16:24])
        return "image/png", ".png", w, h
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg", ".jpg", 0, 0
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", ".webp", 0, 0
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif", ".gif", 0, 0
    if data[:2] == b"BM":
        return "image/bmp", ".bmp", 0, 0
    raise DiffusionError(
        "the server returned data that is not a recognised image (PNG/JPEG/WEBP/GIF/BMP) — "
        "check the profile's base_url and model"
    )


def _sd_base(base):
    """The server root for sd-server's own /sdcpp/v1/* endpoints. A bare
    host:port (no path) is the root; a base_url that already carries /v1 is
    stripped back to the root so /sdcpp/v1/... is not doubled."""
    b = (base or "").rstrip("/")
    if b.endswith("/v1"):
        b = b[:-3]
    return b


async def sd_server_status(profile, timeout=PROBE_TIMEOUT):
    """Best-effort sd-server (stable-diffusion.cpp) model status.

    sd-server exposes its loaded recipe at GET {root}/sdcpp/v1/models/status:
    {recipe, models: {diffusion_model, llm, vae}, state: configured|...}.
    Returns {ok, state, recipe, models, defaults} or None when the server is
    not sd-server (404/405/non-JSON) or unreachable — never raises, never
    blocks generation. `defaults` comes from GET {root}/sdcpp/v1/recipes
    (the matching recipe's steps/cfg/sampler/size) when available."""
    base = (profile or {}).get("base_url") or ""
    if not base:
        return None
    root = _sd_base(base)
    headers = {}
    if profile.get("api_key"):
        headers["Authorization"] = f"Bearer {profile['api_key']}"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=min(timeout, 3.0))) as c:
            resp = await c.get(root + "/sdcpp/v1/models/status", headers=headers)
            if resp.status_code != 200:
                return None
            try:
                data = resp.json()
            except ValueError:
                return None
            if not isinstance(data, dict):
                return None
            state = str(data.get("state") or "").strip()
            recipe = str(data.get("recipe") or "").strip()
            models = data.get("models") if isinstance(data.get("models"), dict) else {}
            out = {
                "ok": True,
                "state": state,
                "recipe": recipe,
                "models": {str(k): str(v) for k, v in models.items() if v},
                "defaults": {},
            }
            if recipe:
                try:
                    r2 = await c.get(root + "/sdcpp/v1/recipes", headers=headers)
                    if r2.status_code == 200:
                        rdata = r2.json()
                        items = rdata.get("recipes") if isinstance(rdata, dict) else None
                        if isinstance(items, list):
                            for it in items:
                                if isinstance(it, dict) and str(it.get("id") or "") == recipe:
                                    d = it.get("defaults")
                                    if isinstance(d, dict):
                                        out["defaults"] = d
                                    break
                except (httpx.HTTPError, ValueError):
                    pass
            return out
    except httpx.HTTPError:
        return None


def sd_status_text(status):
    """One-line human summary of an sd_server_status() result ('' when None)."""
    if not status:
        return ""
    bits = []
    if status.get("recipe"):
        bits.append(f"recipe {status['recipe']}")
    if status.get("state"):
        bits.append(f"state {status['state']}")
    models = status.get("models") or {}
    if models.get("diffusion_model"):
        bits.append(f"model {models['diffusion_model']}")
    d = status.get("defaults") or {}
    if d:
        db = []
        if d.get("steps") is not None:
            db.append(f"steps {d['steps']}")
        if d.get("cfg_scale") is not None:
            db.append(f"cfg {d['cfg_scale']}")
        if d.get("sampling_method"):
            db.append(f"sampler {d['sampling_method']}")
        if d.get("width") and d.get("height"):
            db.append(f"{d['width']}x{d['height']}")
        if db:
            bits.append("defaults: " + ", ".join(db))
    return " · ".join(bits)


async def _openai_images(profile, payload, timeout):
    """POST {base_url}/images/generations with response_format=b64_json and
    decode the first image. Returns (bytes, elapsed_seconds)."""
    base = profile.get("base_url") or ""
    if not base:
        raise DiffusionError(
            f"diffusion profile {profile.get('label')!r} has no base_url — add the server URL "
            "in Settings → Diffusion profiles"
        )
    # A bare host:port base_url (no path) means the server's OpenAI root is
    # /v1 — sd-server, llama.cpp-style gateways and most local servers serve
    # /v1/images/generations, not /images/generations. An explicit path
    # (…/v1, …/api/v1) is used as given.
    b = base.rstrip("/")
    if not (b.split("://", 1)[-1].count("/")):
        b = b + "/v1"
    url = b + "/images/generations"
    headers = {"Content-Type": "application/json"}
    if profile.get("api_key"):
        headers["Authorization"] = f"Bearer {profile['api_key']}"
    t0 = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0)) as c:
            resp = await c.post(url, json=payload, headers=headers)
    except httpx.TimeoutException:
        raise DiffusionError(f"the diffusion server at {base} did not answer within {int(timeout)}s")
    except httpx.HTTPError as exc:
        raise DiffusionError(f"could not reach the diffusion server at {base}: {exc}")
    elapsed = round(time.monotonic() - t0, 1)
    if resp.status_code != 200:
        body = " ".join((resp.text or "").split())[:300]
        detail = body or resp.reason_phrase or "no response body"
        hint = ""
        if resp.status_code == 404:
            hint = (f" — the server has no OpenAI images endpoint at {url}; "
                    "check the profile's base_url (a bare host:port is treated as /v1)")
        elif resp.status_code in (400, 422) and ("model" in body.lower() or "not loaded" in body.lower()):
            hint = " — the server has no model loaded; load a model in the diffusion server first"
        raise DiffusionError(f"the diffusion server returned HTTP {resp.status_code}: {detail}{hint}")
    try:
        data = resp.json()
    except ValueError:
        raise DiffusionError(
            "the diffusion server returned a non-JSON response — is base_url pointing at an "
            "OpenAI-compatible server?"
        )
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list) or not items:
        raise DiffusionError("the diffusion server response has no data[] image")
    item = items[0] if isinstance(items[0], dict) else {}
    b64 = item.get("b64_json")
    if not b64:
        if item.get("url"):
            raise DiffusionError(
                "the diffusion server returned a URL instead of b64_json — this adapter expects "
                "response_format=b64_json (check the server's OpenAI images endpoint)"
            )
        raise DiffusionError("the diffusion server response has no b64_json image data")
    try:
        raw = base64.b64decode(b64)
    except Exception:
        raise DiffusionError("the diffusion server returned invalid base64 image data")
    if not raw:
        raise DiffusionError("the diffusion server returned an empty image")
    if len(raw) > MAX_IMAGE_BYTES:
        raise DiffusionError(
            f"the generated image is too large ({_fmt_size(len(raw))} — max {_fmt_size(MAX_IMAGE_BYTES)})"
        )
    return raw, elapsed


async def generate_image(profile, *, prompt, negative_prompt=None, width=None, height=None,
                         steps=None, cfg=None, seed=None, sampler=None, scheduler=None,
                         timeout=None):
    """Generate one image with `profile`. Returns
    {ok, data (bytes), mime, ext, width, height, seed, elapsed, profile}.
    Raises DiffusionError with a message the model can act on."""
    kind = (profile or {}).get("kind") or ""
    label = (profile or {}).get("label") or "?"
    if kind != "openai_images":
        raise DiffusionError(
            f"diffusion profile {label!r} uses kind {kind!r} — only 'openai_images' is "
            "implemented so far (the a1111 and comfy adapters come in a later phase)"
        )
    prompt = str(prompt or "").strip()
    if not prompt:
        raise DiffusionError("'prompt' is required — describe the image you want")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise DiffusionError(f"prompt is too long ({len(prompt)} chars — max {MAX_PROMPT_CHARS})")
    w = _clamp(width, MIN_SIZE, MAX_SIZE, DEFAULT_SIZE) if width is not None else DEFAULT_SIZE
    h = _clamp(height, MIN_SIZE, MAX_SIZE, DEFAULT_SIZE) if height is not None else DEFAULT_SIZE
    st = _clamp(steps, MIN_STEPS, MAX_STEPS, None) if steps is not None else None
    if st is None and profile.get("steps"):
        st = _clamp(profile.get("steps"), MIN_STEPS, MAX_STEPS, None)
    cf = _clamp_float(cfg, MIN_CFG, MAX_CFG) if cfg is not None else None
    sd = None
    if seed is not None:
        try:
            sd = int(seed)
        except (TypeError, ValueError):
            sd = None
        if sd is not None and sd < 0:
            sd = None  # negative = random
    payload = {
        "prompt": prompt,
        "n": 1,
        "size": f"{w}x{h}",
        "response_format": "b64_json",
    }
    if profile.get("model"):
        payload["model"] = profile["model"]
    if negative_prompt:
        payload["negative_prompt"] = str(negative_prompt).strip()[:MAX_NEGATIVE_CHARS]
    if st is not None:
        payload["steps"] = st
    if cf is not None:
        payload["cfg_scale"] = cf
    if sd is not None:
        payload["seed"] = sd
    smp = _clean_sampler(sampler) if sampler else (profile.get("sampler") or "")
    sch = _clean_scheduler(scheduler) if scheduler else (profile.get("scheduler") or "")
    if smp:
        payload["sampler"] = smp
    if sch:
        payload["scheduler"] = sch
    budget = float(timeout or profile.get("timeout_s") or DEFAULT_TIMEOUT)
    try:
        raw, elapsed = await _openai_images(profile, payload, budget)
    except DiffusionError as exc:
        # sd-server answers 503 model_not_loaded until a model is loaded; ask
        # its own status endpoint so the model gets a clear message instead of
        # a raw HTTP error.
        status = await sd_server_status(profile)
        if status and status.get("state") and status.get("state") != "configured":
            raise DiffusionError(
                f"the diffusion server has no model loaded (state {status['state']}) — "
                "load a model in the diffusion server (or its WebUI) first; "
                f"{sd_status_text(status)}"
            )
        raise
    mime, ext, pw, ph = _sniff_image(raw)
    return {
        "ok": True,
        "data": raw,
        "mime": mime,
        "ext": ext,
        "width": pw or w,
        "height": ph or h,
        "seed": sd,
        "steps": st,
        "sampler": smp or None,
        "scheduler": sch or None,
        "elapsed": elapsed,
        "profile": label,
    }


def clean_probe_target(kind, base_url):
    """Validate a probe request (POST /api/diffusion/test). Raises ValueError
    with a teaching message; returns (kind, base_url)."""
    k = str(kind or "").strip().lower()
    if k not in DIFFUSION_KINDS:
        raise ValueError(f"kind must be one of {' | '.join(DIFFUSION_KINDS)} (got {k or 'empty'!r})")
    base = _clean_base_url(base_url)
    if not base:
        raise ValueError("base_url is required — enter the server URL")
    return k, base


def _probe_detail(kind, path, resp, model):
    """Short human detail for a 200 probe response (never raises)."""
    where = f"GET {path or '/'} → 200"
    if kind == "openai_images" and path == "/models":
        try:
            data = resp.json()
        except ValueError:
            return where
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return where
        ids = [str(i.get("id")) for i in items if isinstance(i, dict) and i.get("id")]
        detail = f"{where} · {len(ids)} model{'s' if len(ids) != 1 else ''}"
        if model:
            detail += f" · model {model} found" if model in ids else f" · model {model} not listed"
        return detail
    if kind == "a1111" and path == "/sdapi/v1/sd-models":
        try:
            data = resp.json()
        except ValueError:
            return where
        if isinstance(data, list):
            return f"{where} · {len(data)} checkpoint{'s' if len(data) != 1 else ''}"
        return where
    if kind == "comfy" and path == "/system_stats":
        try:
            data = resp.json()
        except ValueError:
            return where
        ver = ((data.get("system") or {}).get("comfyui_version")) if isinstance(data, dict) else None
        return f"{where} · ComfyUI {ver}" if ver else where
    return where


async def probe(kind, base_url, model="", api_key="", timeout=PROBE_TIMEOUT):
    """Lightweight reachability probe behind [ test ] on the diffusion cards:
    a cheap GET (never a generation). Returns {ok, status, detail}; never
    raises. Contacts only base_url — the same trust boundary as the adapter
    (localhost is the normal case, so there is no SSRF guard here)."""
    try:
        kind, base = clean_probe_target(kind, base_url)
    except ValueError as exc:
        return {"ok": False, "status": 0, "detail": str(exc)}
    base = base.rstrip("/")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    if kind == "openai_images":
        # The generation endpoint lives under /v1 on sd-server and most local
        # gateways. A base_url that already carries a path (…/v1) is probed
        # as given; a bare host:port gets /v1/models first, then /models and
        # the root as fallbacks.
        if base.split("://", 1)[-1].count("/"):
            paths = ["/models", ""]
        else:
            paths = ["/v1/models", "/models", ""]
    elif kind == "a1111":
        paths = ["/sdapi/v1/sd-models"]
    else:
        paths = ["/system_stats"]
    note = ""
    if kind == "a1111":
        note = " — adapter lands in Phase 1 (generate_image not wired yet)"
    elif kind == "comfy":
        note = " — adapter lands in Phase 2 (generate_image not wired yet)"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=min(timeout, 3.0))) as c:
            for path in paths:
                try:
                    resp = await c.get(base + path, headers=headers)
                except httpx.TimeoutException:
                    return {"ok": False, "status": 0, "detail": f"no answer within {int(timeout)}s (GET {path or '/'})"}
                except httpx.HTTPError as exc:
                    return {"ok": False, "status": 0, "detail": f"could not reach {base}: {exc}"}
                if resp.status_code == 200:
                    return {"ok": True, "status": 200, "detail": _probe_detail(kind, path, resp, model) + note}
                if path == "/models" and resp.status_code in (404, 405):
                    continue  # no /models — fall back to the server root
                body = " ".join((resp.text or "").split())[:160]
                return {"ok": False, "status": resp.status_code,
                        "detail": f"HTTP {resp.status_code} from GET {path or '/'}" + (f": {body}" if body else "")}
    except httpx.HTTPError as exc:
        return {"ok": False, "status": 0, "detail": f"could not reach {base}: {exc}"}
    return {"ok": False, "status": 0, "detail": "no response"}
