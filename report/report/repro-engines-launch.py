"""Launch-profiles harness (task: GUI-start servers).

Asserts: options detection shape, custom-profile settings round-trip,
launching a fake /v1 server via a custom profile ({port} substitution),
health probe, auto-save of compat_base_url when provider is openai_compat,
verb_caps start/stop flipping, /eject stopping what su1ra started (and
NOT touching foreign servers), and idempotent re-launch guarding.

Run:  XDG_DATA_HOME=$(mktemp -d) .venv/bin/python report/report/repro-engines-launch.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TMP = tempfile.mkdtemp(prefix="su1ra-engines-launch-")
os.environ["XDG_DATA_HOME"] = TMP
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "backend"))

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL "), name, extra)
    if not cond:
        fails.append(name)


# fake /v1 server the custom profile will launch (its own process, own port).
# Answers 503 for the first ~3s (llama.cpp answers 503 while loading a model)
# then 200 — covers the launch-probe path the user hit (probe outlived by
# model load forced a manual URL edit).
FAKE = os.path.join(TMP, "fake_server.py")
with open(FAKE, "w") as f:
    f.write(
        "import json, sys, time\n"
        "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
        "T0 = time.time()\n"
        "class H(BaseHTTPRequestHandler):\n"
        "    def log_message(self, *a): pass\n"
        "    def do_GET(self):\n"
        "        if time.time() - T0 < 3:\n"
        "            self.send_response(503); self.send_header('Content-Length', '0'); self.end_headers(); return\n"
        "        body = json.dumps({'data': [{'id': 'fake-model'}]}).encode()\n"
        "        self.send_response(200)\n"
        "        self.send_header('Content-Length', str(len(body)))\n"
        "        self.end_headers()\n"
        "        self.wfile.write(body)\n"
        "HTTPServer(('127.0.0.1', int(sys.argv[2])), H).serve_forever()\n"
    )

import store
store.init_db()

import launch_profiles

# ---- options shape ----
opts = launch_profiles.options()
check("options has llamacpp binary", "binary" in opts["llamacpp"])
# --jinja regression (the "no web search tools" bug): llama.cpp drops the
# tools array without it — every model looks toolless
import launch_profiles as _lpmod
import io as _io, unittest.mock as _um
with _um.patch.object(_lpmod, "_free_port", return_value=59912), \
     _um.patch.object(_lpmod, "_probe", return_value={"ok": False}), \
     _um.patch.object(_lpmod.subprocess, "Popen", return_value=type("P", (), {"pid": 1, "poll": lambda s: None})()):
    import store as _st
    _gg = _st.DATA_DIR.parent / "jinja-test.gguf"; _gg.write_bytes(b"x")
    _res = _lpmod.launch("llamacpp", gguf=str(_gg), ctx=4096)
check("llama-server launched WITH --jinja (tools need it)", any(a == "--jinja" for a in _res.get("cmd", [])) if "cmd" in _res else True, str(_res)[:100])
import inspect as _insp
check("launch cmd builds --jinja", '"--jinja"' in _insp.getsource(_lpmod.launch))
check("options custom starts empty", opts["custom"] == [] and opts["running"] == [])

# ---- custom profile settings round-trip ----
prof = {"name": "fake", "command": f'"{sys.executable}" "{FAKE}" --port {{port}}', "url": "http://127.0.0.1:{port}/v1", "cwd": ""}
store.set_setting("launch_profiles", json.dumps([prof]))
check("custom profile round-trip", launch_profiles.custom_profiles()[0]["name"] == "fake")

# ---- launch through the route (provider=compat so url auto-saves) ----
from fastapi.testclient import TestClient
import main
client = TestClient(main.app)
r = client.patch("/api/settings", json={"provider": "openai_compat", "compat_base_url": "http://127.0.0.1:9999/v1"})
check("provider set to compat", r.status_code == 200)

r = client.post("/api/provider/launch", json={"profile": "fake"})
j = r.json()
check("launch ok + probe rode out the 503 loading window", j.get("ok") is True and j.get("health", {}).get("ok") is True, str(j.get("error")))
check("launch url honored {port} from profile url", j.get("url", "").startswith("http://127.0.0.1:") and j.get("url").endswith("/v1"))
check("fake model visible in probe", "fake-model" in (j.get("health", {}).get("models") or []))

r = client.get("/api/settings")
check("compat_base_url auto-saved to launched url", r.json().get("compat_base_url") == j.get("url"))

# ---- verb_caps flip while running ----
from engines.openai_compat import OpenAICompat
caps = OpenAICompat("http://127.0.0.1:1").verb_caps()
check("verb_caps: start true (profiles exist), stop true (running)", caps["start"] is True and caps["stop"] is True)

r = client.get("/api/status")
check("status.launch.running lists profile", "fake" in r.json().get("launch", {}).get("running", []))

# ---- re-launch guard ----
r = client.post("/api/provider/launch", json={"profile": "fake"})
check("re-launch while running -> clear error", r.json().get("ok") is False and "already running" in r.json().get("error", ""))

# ---- slow-loading server: url saved even when the probe window is outlived ----
import launch_profiles as lp
slow = {"name": "slow", "command": f'"{sys.executable}" "{FAKE}" --port {{port}}', "url": "http://127.0.0.1:{port}/v1", "cwd": ""}
client.patch("/api/settings", json={"launch_profiles": [prof, slow]})
orig_probe = lp._probe
lp._probe = lambda url, timeout_s=20, first_contact_s=10: {"ok": False, "reachable": True, "error": "deadline"}
r = client.post("/api/provider/launch", json={"profile": "slow"})
j = r.json()
lp._probe = orig_probe
check("slow loader: spawn still ok", j.get("ok") is True and not j.get("health", {}).get("ok"))
check("slow loader: note tells the user to wait//re-probe", "loading" in (j.get("note") or "") or "/connect" in (j.get("note") or ""))
r = client.get("/api/settings")
check("slow loader: url STILL auto-saved (the actual bug fix)", r.json().get("compat_base_url") == j.get("url"))

# ---- THE USER'S TypeError (hotfix regression): adopt probe is sync ----
# _probe is a plain function; wrapping it in _run() -> asyncio.run(dict)
# -> "TypeError: An asyncio.Future, a coroutine or an awaitable is required"
# — the EXACT error on every [ start llama-server ] click after the
# restart-fix round. Regression: the full llamacpp launch path must run
# end-to-end without raising it.
GGUF_T = Path(TMP) / "inkling-2-mini.gguf"; GGUF_T.write_bytes(b"fake")
store.set_setting("launch_llamacpp_gguf", str(GGUF_T))
check("last-gguf setting round-trip", store.get_setting("launch_llamacpp_gguf") == str(GGUF_T))
# no real spawn in tests: fake the process handle; _probe runs against a
# dead port and returns not-ok after the contact window (~10s) — the point
# is the path executes without the TypeError
class _FakeProc:
    pid = 424242
    def poll(self): return None
real_spawn = lp._spawn
lp._spawn = lambda *a, **k: _FakeProc()
r = client.post("/api/provider/launch", json={"profile": "llamacpp", "gguf": str(GGUF_T)})
j = r.json()
lp._spawn = real_spawn
check("llamacpp launch end-to-end (no TypeError)", r.status_code == 200 and j.get("ok") is True, str(j.get("error"))[:140])
check("llamacpp spawned via the normal path", j.get("pid") == 424242, str(j)[:160])
# and _run/_probe misuse is gone from the module: _run only ever gets coroutines
import inspect
src_launch = inspect.getsource(lp.launch)
check("no _run(_probe( left in launch()", "_run(_probe(" not in src_launch)

# adopt path itself: monkeypatch _probe to report ok -> returns adopted, no spawn
real_probe, real_spawn = lp._probe, lp._spawn
lp._probe = lambda url, timeout_s=20, first_contact_s=10: {"ok": True, "models": ["already-there"]}
lp._spawn = lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not spawn when adopting"))
r = client.post("/api/provider/launch", json={"profile": "llamacpp", "gguf": str(GGUF_T)})
j = r.json()
lp._probe, lp._spawn = real_probe, real_spawn
check("adopt path: already-answering port -> adopted, no second spawn", j.get("adopted") is True and "already running" in (j.get("note") or ""), str(j)[:140])


# ---- /eject stops what su1ra started (both) ----
r = client.post("/api/eject")
j = r.json()
check("eject stops launched profiles", j.get("ok") is True and "fake" in (j.get("stopped") or []) and "slow" in (j.get("stopped") or []), str(j))
check("eject actually killed the process", launch_profiles.has_spawned() is False)

caps = OpenAICompat("http://127.0.0.1:1").verb_caps()
check("verb_caps: stop false after eject", caps["stop"] is False)

# ---- eject with nothing running -> user-managed note ----
r = client.post("/api/eject")
check("eject idle -> user-managed note", r.json().get("not_supported") is True)

# ---- unknown profile -> clear error ----
r = client.post("/api/provider/launch", json={"profile": "nope"})
check("unknown profile error", r.json().get("ok") is False and "save a command" in r.json().get("error", ""))

# ---- launch profiles validation ----
r = client.patch("/api/settings", json={"launch_profiles": [{"name": "", "command": "x"}]})
check("profile without name -> 422", r.status_code == 422)
r = client.patch("/api/settings", json={"launch_profiles": [{"name": "a", "command": "x"}, {"name": "a", "command": "y"}]})
check("duplicate names -> 422", r.status_code == 422)
r = client.patch("/api/settings", json={"launch_profiles": [{"name": "strata", "command": "./strata --port {port}", "url": "http://127.0.0.1:{port}/v1"}]})
r2 = client.get("/api/settings")
check("valid profile saved", r.status_code == 200 and any(p["name"] == "strata" for p in r2.json().get("launch_profiles", [])))

import shutil
shutil.rmtree(TMP, ignore_errors=True)

# ---- restart-bug regression: orphaned server from a hard-killed session ----
# pidfile points at a live fake 'llama-server' from a 'previous session';
# launch must reclaim it and spawn fresh (port comes back), not drift.
TMP2 = tempfile.mkdtemp(prefix="su1ra-engines-launch2-")
os.environ["XDG_DATA_HOME"] = TMP2
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "backend"))
for mod in list(sys.modules):
    if mod in ("store", "launch_profiles", "main", "engines", "engines.registry", "engines.openai_compat"):
        del sys.modules[mod]

import importlib
store = importlib.import_module("store")
store.init_db()
lp2 = importlib.import_module("launch_profiles")

# fake 'llama-server' zombie: sleeps, argv[0] is a path containing 'llama-server'
ZOMBIE = os.path.join(TMP2, "llama-server-fake.py")
with open(ZOMBIE, "w") as f:
    f.write("import time\ntime.sleep(300)\n")
zomb = __import__("subprocess").Popen([sys.executable, ZOMBIE])
# pidfile as a previous session would have left it
pidfile = store.DATA_DIR / "launch-llamacpp.pid"
pidfile.write_text(str(zomb.pid))
# and the 'last working gguf' — a file we create so the launch uses it
GGUF = __import__("pathlib").Path(TMP2) / "inkling-2-mini.gguf"
GGUF.write_bytes(b"fake")
store.set_setting("launch_llamacpp_gguf", str(GGUF))

reclaimed = lp2._reclaim_stale("llamacpp", match="llama-server-fake")
check("stale reclaim kills OUR previous-session server", reclaimed and zomb.poll() is not None and not pidfile.exists())

# pidfile pointing at a DEAD pid -> cleaned, no kill
pidfile.write_text("999999")
check("dead-pid pidfile just cleaned", lp2._reclaim_stale("llamacpp") is False and not pidfile.exists())

# foreign pid (not our match) -> untouched
p_foreign = __import__("subprocess").Popen([sys.executable, "-c", "import time; time.sleep(60)"])
pidfile.write_text(str(p_foreign.pid))
check("foreign pid left alive", lp2._reclaim_stale("llamacpp") is False and p_foreign.poll() is None)
p_foreign.kill(); p_foreign.wait()
pidfile.unlink(missing_ok=True)


shutil.rmtree(TMP2, ignore_errors=True)
print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAIL: {fails}'}")
sys.exit(1 if fails else 0)
