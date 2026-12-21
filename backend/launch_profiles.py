"""Launch profiles: GUI buttons that START local inference servers.

Presets su1ra knows how to launch, plus user-saved custom profiles:
  llamacpp  - find llama-server on PATH / common build dirs, launch with a
              picked GGUF (-c ctx --port port). Context is FIXED at launch
              for llama.cpp — that is why the picker exists.
  lmstudio  - run `lms server start` (their official CLI). Fire-and-forget:
              the LM Studio app owns the process, su1ra only probes.
  custom    - the user's own start command (Strata, tqLLM, anything), saved
              in settings and turned into a button.

Spawned processes live in the same discipline as ollama.py's spawned server:
tracked, killed on window close (atexit), stoppable via /eject. Servers the
user started themselves are never touched.

Launches probe the port afterwards and return the health result — the UI
then saves the URL as compat_base_url and lists models.
"""

import atexit
import glob
import json
import os
import socket
import struct
import subprocess
import time
from pathlib import Path

import httpx

import ollama  # reuse _assign_kill_on_close (Windows Job) + DATA_DIR via store
import store

# dirs where llama.cpp's llama-server commonly sits (in addition to PATH)
_LLAMACPP_DIRS = [
    str(Path.home() / "llama.cpp" / "build" / "bin"),
    str(Path.home() / "llama.cpp"),
    str(Path.home() / ".local" / "bin"),
    "/usr/bin",
    "/usr/local/bin",
]
# where GGUF models are usually kept (first existing dir is scanned)
_GGUF_DIRS = [
    str(Path.home() / ".cache" / "llama.cpp"),
    str(Path.home() / "models"),
    str(Path.home() / ".models"),
    str(Path.home() / "Downloads"),
]
_spawned = {}  # profile name -> Popen (llamacpp + custom; lms is not ours)


def _free_port(start):
    port = start
    for _ in range(20):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                port += 1
    return start


def find_llama_server():
    p = __import__("shutil").which("llama-server")
    if p:
        return p
    # the app-installed binary first (engine_installer target dir)
    for d in (store.DATA_DIR / "bin", *_LLAMACPP_DIRS):
        p = Path(d) / "llama-server"
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return None


def _gguf_kind(path):
    """Classify a .gguf by filename: 'mmproj' (multimodal projector),
    'mtp' (multi-token-prediction draft head), or 'model' (a real model).
    These auxiliary files are NOT standalone models — offering them in the
    model picker is wrong; they belong to a model and are auto-detected."""
    name = os.path.basename(path).lower()
    if "mmproj" in name:
        return "mmproj"
    stem = name[:-5] if name.endswith(".gguf") else name
    if stem.startswith(("mtp-", "mtp_")) or stem.endswith(("-mtp", "_mtp")) or "-mtp-" in stem or "_mtp_" in stem:
        return "mtp"
    return "model"


def _all_ggufs():
    out = []
    seen = set()
    for d in _GGUF_DIRS:
        for p in glob.glob(os.path.join(d, "**", "*.gguf"), recursive=True):
            if p not in seen:
                seen.add(p)
                out.append(p)
    return sorted(out)


def find_ggufs():
    """Real model files only — auxiliary mmproj/mtp files are excluded from
    the picker (they are attached automatically by detect_aux)."""
    return [p for p in _all_ggufs() if _gguf_kind(p) == "model"][:20]


def _roots():
    """Filesystem roots for the model browser: every drive on Windows
    (C:\\, D:\\, E:\\ ...), / on POSIX. Never raises."""
    if os.name == "nt":
        try:
            import string
            return [f"{d}:\\" for d in string.ascii_uppercase if os.path.isdir(f"{d}:\\")]
        except Exception:
            return ["C:\\"]
    return ["/"]


def browse_dir(path=None):
    """List one directory for the model file browser: subfolders + .gguf
    files (with sizes). `path` empty/None -> the roots list. Returns
    {path, parent, roots, dirs:[{name,path}], files:[{name,path,size,
    kind}], error?}. Never raises."""
    out = {"path": "", "parent": None, "roots": _roots(), "dirs": [], "files": []}
    if not path:
        return out
    try:
        p = Path(path).expanduser()
        if not p.is_dir():
            out["error"] = f"not a folder: {path}"
            return out
        p = p.resolve()
        out["path"] = str(p)
        parent = p.parent
        out["parent"] = None if str(parent) == str(p) else str(parent)
        dirs, files = [], []
        with os.scandir(p) as it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        dirs.append({"name": e.name, "path": e.path})
                    elif e.name.lower().endswith(".gguf"):
                        files.append({"name": e.name, "path": e.path,
                                      "size": e.stat().st_size,
                                      "kind": _gguf_kind(e.name)})
                except OSError:
                    continue
        dirs.sort(key=lambda d: d["name"].lower())
        files.sort(key=lambda f: f["name"].lower())
        out["dirs"], out["files"] = dirs, files
    except Exception as exc:
        out["error"] = f"{exc.__class__.__name__}: {exc}"
    return out


def search_ggufs(root, query="", limit=200):
    """Recursive .gguf search under `root` (a folder or a drive) filtered by
    `query` (case-insensitive substring of the filename). Skips hidden /
    system dirs and stops at `limit` hits. Returns {root, results:[{name,
    path, size, kind}], truncated}. Never raises."""
    out = {"root": str(root or ""), "results": [], "truncated": False}
    if not root:
        return out
    q = (query or "").strip().lower()
    skip = {"$recycle.bin", "system volume information", "windows", "program files",
            "program files (x86)", "programdata", "node_modules", ".git",
            "__pycache__", "appdata"}
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames
                           if not d.startswith(".") and d.lower() not in skip]
            for fn in filenames:
                if not fn.lower().endswith(".gguf"):
                    continue
                if q and q not in fn.lower():
                    continue
                full = os.path.join(dirpath, fn)
                try:
                    size = os.path.getsize(full)
                except OSError:
                    size = 0
                out["results"].append({"name": fn, "path": full, "size": size,
                                       "kind": _gguf_kind(fn)})
                if len(out["results"]) >= limit:
                    out["truncated"] = True
                    return out
    except Exception as exc:
        out["error"] = f"{exc.__class__.__name__}: {exc}"
    return out


def gguf_info(path):
    """Everything the launch UI needs for ONE picked .gguf (not only the
    auto-scanned ones): kind, size, aux files, engram, trained context."""
    try:
        p = str(Path(path).expanduser().resolve())
        if not os.path.isfile(p):
            return {"path": p, "error": "file not found"}
        return {
            "path": p,
            "name": os.path.basename(p),
            "size": os.path.getsize(p),
            "kind": _gguf_kind(p),
            "aux": detect_aux(p),
            "engram": engram_info(p),
            "context_length": gguf_context_length(p),
        }
    except Exception as exc:
        return {"path": str(path), "error": f"{exc.__class__.__name__}: {exc}"}


def _stem_tokens(path):
    """Lowercase alnum tokens of a filename stem, minus the aux prefix."""
    stem = Path(path).stem.lower()
    for prefix in ("mmproj-", "mmproj_", "mtp-", "mtp_"):
        if stem.startswith(prefix):
            stem = stem[len(prefix):]
    return {t for t in __import__("re").split(r"[^a-z0-9]+", stem) if t}


def detect_aux(model_path):
    """Find the mmproj (vision projector) and mtp (speculative draft head)
    that belong to `model_path`, if any.

    Algorithm: scan the model's own directory for .gguf files classified as
    mmproj/mtp, then rank by token overlap with the model's stem — an exact
    stem match wins, then the most shared tokens, then a lone candidate in
    the same directory (the common case: one model + its aux files in one
    folder). Returns {"mmproj": path|None, "mtp": path|None}.
    """
    model_dir = os.path.dirname(os.path.abspath(model_path))
    model_tokens = _stem_tokens(model_path)
    out = {"mmproj": None, "mtp": None}
    for kind in ("mmproj", "mtp"):
        # scan the model's OWN directory — a model picked through the file
        # browser can live on any drive, outside the auto-scanned folders
        try:
            siblings = [os.path.join(model_dir, n) for n in os.listdir(model_dir)
                        if n.lower().endswith(".gguf")]
        except OSError:
            siblings = []
        cands = [p for p in siblings if _gguf_kind(p) == kind]
        if not cands:
            continue
        if len(cands) == 1:
            out[kind] = cands[0]
            continue
        # rank: exact stem match > token overlap > shortest name
        def score(p):
            t = _stem_tokens(p)
            return (Path(p).stem.lower() == Path(model_path).stem.lower(),
                    len(t & model_tokens), -len(os.path.basename(p)))
        out[kind] = max(cands, key=score)
    return out


def gguf_context_length(path):
    """Read the model's TRAINED context window from the GGUF header metadata
    (`<arch>.context_length`). llama-server's /props only exposes the
    launch-time `-c` value (n_ctx) — that is the server's working context,
    not the model's trained window, so the UI must not call it "model max".
    Returns 0 when the file is missing / not a GGUF / has no such key."""
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"GGUF":
                return 0
            version = struct.unpack("<I", f.read(4))[0]
            if version not in (1, 2, 3):
                return 0
            _n_tensors, n_kv = struct.unpack("<QQ", f.read(16))
            if n_kv > 100000:
                return 0

            def rstr():
                n = struct.unpack("<Q", f.read(8))[0]
                if n > 1 << 20:
                    raise ValueError("bad string length")
                return f.read(n).decode("utf-8", "replace")

            sizes = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
            fmts = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}

            def skip_value(t):
                if t == 8:
                    rstr()
                elif t == 9:
                    et = struct.unpack("<I", f.read(4))[0]
                    n = struct.unpack("<Q", f.read(8))[0]
                    if et == 8:
                        for _ in range(n):
                            rstr()
                    elif et in sizes:
                        f.seek(sizes[et] * n, 1)
                    else:
                        raise ValueError("bad array type")
                elif t in sizes:
                    f.seek(sizes[t], 1)
                else:
                    raise ValueError("bad value type")

            for _ in range(n_kv):
                key = rstr()
                t = struct.unpack("<I", f.read(4))[0]
                if key.endswith(".context_length") and t in fmts:
                    val = struct.unpack("<" + fmts[t], f.read(sizes[t]))[0]
                    return int(val) if isinstance(val, int) and val > 0 else 0
                skip_value(t)
    except Exception:
        return 0
    return 0


def find_lms():
    return __import__("shutil").which("lms")


def custom_profiles():
    raw = store.get_setting("launch_profiles") or "[]"
    try:
        profiles = json.loads(raw)
        return profiles if isinstance(profiles, list) else []
    except json.JSONDecodeError:
        return []


def save_custom_profiles(profiles):
    store.set_setting("launch_profiles", json.dumps(profiles))


def has_spawned():
    return any(p.poll() is None for p in _spawned.values())


def spawned_names():
    return [n for n, p in _spawned.items() if p.poll() is None]


def _aux_enabled(setting_key):
    """Aux-file toggle: default ON (absent setting = enabled)."""
    return store.get_setting(setting_key) != "0"


# Extra startup flags the user saves per engine (settings launch_flags_<engine>).
# Appended verbatim (shlex-split) to the launch command on every launch, so a
# MoE offload flag like --cpu-moe is typed once and survives restarts.
_FLAGS_KEY = "launch_flags_%s"


def engine_flags(engine):
    return (store.get_setting(_FLAGS_KEY % engine) or "").strip()


def set_engine_flags(engine, text):
    store.set_setting(_FLAGS_KEY % engine, (text or "").strip())


def _flag_args(engine):
    text = engine_flags(engine)
    return _shsplit(text) if text else []


def _gguf_kv(path):
    """Read the GGUF header metadata into a dict (key -> value). Arrays are
    skipped (only the scalar/string keys matter here: architecture, context
    length, embedding length). Returns {} on any parse failure."""
    out = {}
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"GGUF":
                return out
            version = struct.unpack("<I", f.read(4))[0]
            if version not in (1, 2, 3):
                return out
            _n_tensors, n_kv = struct.unpack("<QQ", f.read(16))
            if n_kv > 100000:
                return out

            def rstr():
                n = struct.unpack("<Q", f.read(8))[0]
                if n > 1 << 20:
                    raise ValueError("bad string length")
                return f.read(n).decode("utf-8", "replace")

            sizes = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
            fmts = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}

            def skip_value(t):
                if t == 8:
                    rstr()
                elif t == 9:
                    et = struct.unpack("<I", f.read(4))[0]
                    n = struct.unpack("<Q", f.read(8))[0]
                    if et == 8:
                        for _ in range(n):
                            rstr()
                    elif et in sizes:
                        f.seek(sizes[et] * n, 1)
                    else:
                        raise ValueError("bad array type")
                elif t in sizes:
                    f.seek(sizes[t], 1)
                else:
                    raise ValueError("bad value type")

            for _ in range(n_kv):
                key = rstr()
                t = struct.unpack("<I", f.read(4))[0]
                if t == 8:
                    out[key] = rstr()
                elif t in fmts:
                    out[key] = struct.unpack("<" + fmts[t], f.read(sizes[t]))[0]
                else:
                    skip_value(t)
    except Exception:
        return {}
    return out


def engram_info(model_path):
    """Qwen4-style per-layer n-gram embedding ("Engram" / PLE) detection.

    The table is a huge lookup tensor (`per_layer_token_embd`) that llama.cpp
    can read lazily from disk (--lazy-mode on, requires mmap) instead of
    keeping it resident in RAM/VRAM. We detect it from the GGUF metadata:
    `general.architecture` starting with "qwen4" or a `per_layer_token_embd`
    tensor name. Returns {"detected": bool, "arch": str, "table_gib": float}
    (table_gib = 0 when the size is not in the header)."""
    kv = _gguf_kv(model_path)
    arch = str(kv.get("general.architecture") or "").lower()
    detected = arch.startswith("qwen4") or any(
        "per_layer_token_embd" in str(k).lower() for k in kv)
    gib = 0.0
    try:
        # a dedicated per-layer embedding size key wins when present
        for k, v in kv.items():
            kl = str(k).lower()
            if "per_layer" in kl and ("embedding_length" in kl or "n_embd" in kl):
                gib = round(float(v) * 1e9 / (1024 ** 3), 1)
                break
        if not gib:
            n_embd = int(kv.get(f"{arch}.embedding_length") or 0)
            n_vocab = int(kv.get(f"{arch}.vocab_size") or 0)
            n_layer = int(kv.get(f"{arch}.block_count") or 0)
            if n_embd and n_vocab and n_layer:
                # PLE is one table per layer (16 rows/token lookups); the exact
                # width is model-specific, so this is a rough size hint only
                gib = round(n_embd * n_vocab * n_layer * 2 / (1024 ** 3), 1)
    except (TypeError, ValueError):
        gib = 0.0
    return {"detected": bool(detected), "arch": arch, "table_gib": gib}


def _engram_enabled():
    """Engram lazy-load toggle: default ON (absent setting = enabled)."""
    return store.get_setting("launch_llamacpp_engram") != "0"


def options():
    """What the GUI can offer right now — capability data, never provider names."""
    lm = find_lms() is not None
    ggufs = find_ggufs()
    # per-model detected aux files (mmproj / mtp) so the UI can show what
    # will be attached, and the toggles can reflect the persisted state
    aux = {g: detect_aux(g) for g in ggufs}
    engram = {g: engram_info(g) for g in ggufs}
    return {
        "llamacpp": {
            "binary": find_llama_server(),
            "ggufs": ggufs,
            "aux": aux,
            "engram": engram,
            "mmproj_enabled": _aux_enabled("launch_llamacpp_mmproj"),
            "mtp_enabled": _aux_enabled("launch_llamacpp_mtp"),
            "engram_enabled": _engram_enabled(),
            "flags": engine_flags("llamacpp"),
        },
        "lmstudio": lm,
        "lmstudio_flags": engine_flags("lmstudio"),
        "custom": custom_profiles(),
        "running": spawned_names(),
    }


def _log_path(name):
    log_dir = store.DATA_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / f"launch-{name}.log"


def _pid_path(name):
    return store.DATA_DIR / f"launch-{name}.pid"


def _cmdline(pid):
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
    except Exception:
        return ""


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _write_pid(name, proc):
    _pid_path(name).write_text(str(proc.pid))


def _reclaim_stale(name, match="llama-server"):
    """Kill a server left over from a PREVIOUS app session (hard kill skips
    atexit). Only processes recorded in our own pidfile are touched — never
    anything the user started themselves. Returns True if one was reclaimed."""
    try:
        pid = int(_pid_path(name).read_text().strip())
    except Exception:
        return False
    if not _pid_alive(pid):
        _pid_path(name).unlink(missing_ok=True)
        return False
    if match not in _cmdline(pid):
        return False  # pid recycled to something else — leave it alone
    try:
        os.kill(pid, 15)
        for _ in range(20):
            if not _pid_alive(pid):
                break
            time.sleep(0.25)
        else:
            os.kill(pid, 9)
    except OSError:
        pass
    _pid_path(name).unlink(missing_ok=True)
    return True


def _read_pid(name):
    try:
        return int(_pid_path(name).read_text().strip())
    except Exception:
        return None


def _spawn(name, cmd, cwd=None):
    logf = open(_log_path(name), "ab")
    logf.write(f"\n--- launch {time.strftime('%Y-%m-%d %H:%M:%S')}: {' '.join(cmd)}\n".encode())
    logf.flush()
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=logf, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL)
    _spawned[name] = proc
    _write_pid(name, proc)
    ollama._assign_kill_on_close(proc)
    return proc


def _probe(url, timeout_s=20, first_contact_s=10):
    """Wait for /v1/models to answer; returns the compat health dict.

    Two windows: ~first_contact_s for the process to bind its port (a
    ConnectError before that is normal, keep waiting), then up to
    timeout_s total for ok — llama-server answers HTTP 503 while it
    loads the GGUF (can take a minute+ cold), so reachable-but-5xx
    means 'loading', keep waiting. Only auth errors end early (waiting
    cannot fix a bad key)."""
    from engines.openai_compat import OpenAICompat
    eng = OpenAICompat(url)
    deadline = time.time() + timeout_s
    contact_deadline = time.time() + first_contact_s
    health = {}
    while time.time() < deadline:
        health = _run(eng.health())
        if health.get("ok"):
            return health
        if health.get("auth_ok") is False:
            return health  # a bad key will not fix itself
        if not health.get("reachable", False) and time.time() > contact_deadline:
            return health  # nothing listening and the contact window is gone
        time.sleep(1.0)
    return health or {"ok": False, "error": f"nothing answered at {url} within {timeout_s}s"}


def _run(coro):
    # own loop: launch() runs in a worker thread (blocking waits) — the
    # uvicorn loop must not be touched from inside it
    return __import__("asyncio").run(coro)


def launch(profile, gguf=None, ctx=8192, port=None, name=None, command=None, cwd=None):
    """Start a server; returns {ok, url, health, log, profile}. Never raises."""
    try:
        if profile == "llamacpp":
            binary = find_llama_server()
            if not binary:
                return {"ok": False, "error": "llama-server not found — install llama.cpp or add it to PATH"}
            # a past session may have left a server behind (hard kill skips
            # exit cleanup): reclaim OUR pidfile'd one so the port comes back
            _reclaim_stale("llamacpp")
            if _spawned.get("llamacpp") and _spawned["llamacpp"].poll() is None:
                return {"ok": False, "error": "llama-server is already running (su1ra started it) — /eject first"}
            if not gguf:
                gguf = store.get_setting("launch_llamacpp_gguf") or None
            if gguf and os.path.isdir(gguf):
                return {"ok": False, "error": f"'{gguf}' is a folder — pick the .gguf file inside it (e.g. {os.path.join(gguf, '<name>.gguf')})"}
            if gguf and os.path.isfile(gguf) and not gguf.lower().endswith(".gguf"):
                return {"ok": False, "error": f"'{gguf}' is not a .gguf model file"}
            if not gguf or not os.path.isfile(gguf):
                ggufs = find_ggufs()
                if not ggufs:
                    return {"ok": False, "error": "no .gguf model found — pick one in /settings (scanned: ~/models, ~/Downloads, ~/.cache/llama.cpp)"}
                gguf = ggufs[0]
            port = _free_port(port or 8080)
            # if something ALREADY answers on that port, adopt it — a second
            # spawn would just fight it (and drift the port). _probe is
            # SYNC (it runs the async health() itself per attempt) — never
            # wrap it in _run(): asyncio.run(dict) is the exact TypeError
            # a user sees as "a coroutine or an awaitable is required".
            adopted = _probe(url=f"http://127.0.0.1:{port}/v1", timeout_s=2, first_contact_s=0)
            if adopted.get("ok"):
                return {"ok": True, "url": f"http://127.0.0.1:{port}/v1", "profile": "llamacpp",
                        "adopted": True, "log": str(_log_path("llamacpp")), "health": adopted,
                        "note": f"llama-server already running — connected at http://127.0.0.1:{port}/v1"}
            # --jinja is REQUIRED for tool calling (and chat_template_kwargs
            # like enable_thinking) — without it llama-server silently drops
            # the tools array and every model looks toolless
            cmd = [binary, "-m", gguf, "-c", str(int(ctx or 8192)), "--port", str(port), "--jinja"]
            # Aux files that belong to this model: mmproj (vision projector)
            # and mtp (speculative draft head). Auto-detected from the model's
            # directory; each is attached only when its toggle is on (default
            # on) and the file exists. --mmproj enables multimodal; --spec-type
            # draft-mtp + --spec-draft-model enables MTP speculative decoding.
            aux = detect_aux(gguf)
            aux_used = {}
            if aux.get("mmproj") and _aux_enabled("launch_llamacpp_mmproj"):
                cmd += ["--mmproj", aux["mmproj"]]
                aux_used["mmproj"] = aux["mmproj"]
            if aux.get("mtp") and _aux_enabled("launch_llamacpp_mtp"):
                cmd += ["--spec-type", "draft-mtp", "--spec-draft-model", aux["mtp"]]
                aux_used["mtp"] = aux["mtp"]
            # Qwen4-style Engram (per-layer n-gram embedding) table: keep it
            # out of RAM/VRAM and read rows from disk on demand. --lazy-mode
            # requires mmap (llama-server's default load mode), so pass both
            # explicitly. Only for models that actually carry the table.
            if engram_info(gguf).get("detected") and _engram_enabled():
                cmd += ["--load-mode", "mmap", "--lazy-mode", "on"]
                aux_used["engram"] = "lazy"
            # user-saved startup flags (e.g. --cpu-moe, -ngl 20) — appended last
            # so they can override the defaults above
            flags = _flag_args("llamacpp")
            if flags:
                cmd += flags
                aux_used["flags"] = " ".join(flags)
            store.set_setting("launch_llamacpp_gguf", gguf)  # one-click reuses what worked
            proc = _spawn("llamacpp", cmd)
            url = f"http://127.0.0.1:{port}/v1"
            # model load can easily outlast the probe — the URL is KNOWN
            # (we picked the port), so the probe only grades the wait,
            # never gates saving/using it
            return {"ok": True, "url": url, "profile": "llamacpp",
                    "pid": proc.pid, "log": str(_log_path("llamacpp")),
                    "gguf": gguf, "aux": aux_used,
                    "health": _probe(url, timeout_s=120)}
        if profile == "lmstudio":
            if not find_lms():
                return {"ok": False, "error": "lms CLI not found — install LM Studio and its lms CLI, load a model in its UI"}
            res = subprocess.run(["lms", "server", "start", *_flag_args("lmstudio")], capture_output=True, text=True, timeout=30)
            url = "http://127.0.0.1:1234/v1"
            return {"ok": res.returncode == 0, "url": url, "profile": "lmstudio",
                    "log": (res.stderr or res.stdout or "")[:300],
                    "health": _probe(url)}
        # custom saved profile (or a one-off launch with inline command)
        key = name or profile
        profiles = {p["name"]: p for p in custom_profiles()}
        prof = profiles.get(key)
        command = command or (prof or {}).get("command")
        cwd = cwd or (prof or {}).get("cwd") or None
        if not command:
            return {"ok": False, "error": f"unknown profile '{profile}' — save a command in /settings first"}
        if _spawned.get(key) and _spawned[key].poll() is None:
            return {"ok": False, "error": f"profile '{key}' is already running — /eject first"}
        url_hint = (prof or {}).get("url") or ""
        port = _free_port(port or _port_of(url_hint) or 8080)
        cmd = _shsplit(command.replace("{port}", str(port))) if "{port}" in command else _shsplit(command)
        proc = _spawn(key, cmd, cwd=cwd)
        url = url_hint.replace("{port}", str(port)) or f"http://127.0.0.1:{port}/v1"
        return {"ok": True, "url": url, "profile": key,
                "pid": proc.pid, "log": str(_log_path(key)),
                "health": _probe(url, timeout_s=45)}
    except Exception as exc:
        return {"ok": False, "error": f"{exc.__class__.__name__}: {exc}"}


def _port_of(url):
    try:
        from urllib.parse import urlparse
        port = urlparse(url if "://" in url else f"http://{url}").port
        return port
    except Exception:
        return None


def _shsplit(command):
    import shlex
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def stop_all():
    """Stop every launch-profile server su1ra started. Never touches
    user-started servers. Returns the names actually stopped."""
    stopped = []
    for name, proc in list(_spawned.items()):
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            ollama._reap_children(proc.pid)
            stopped.append(name)
        _spawned.pop(name, None)
        _pid_path(name).unlink(missing_ok=True)
    return stopped


def _stop_quiet():
    try:
        stop_all()
    except Exception:
        pass


atexit.register(_stop_quiet)
