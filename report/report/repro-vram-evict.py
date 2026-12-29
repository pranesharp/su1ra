"""Repro: VRAM-aware orchestrator eviction around diffusion / sub-agent calls.

Covers:
  1. Settings: evict_orchestrator auto|always|never round-trip + 422s, junk
     setting degrades to auto; vram_budget_mb round-trip + 422s (negative,
     over cap, non-numeric); GET /api/settings exposes both.
  2. Diffusion profile `vram_mb`: default 0, round-trip, 422s (negative, over
     cap, non-numeric), listing text carries it.
  3. decide(): auto with a budget (fits / exceeds), always, never, remote
     skipped; is_local_url for localhost / LAN / cloud; engine_is_local.
  4. e2e generate_image with a stub diffusion server + an unload spy engine:
     always evicts, never does not, auto evicts only over budget, a remote
     profile never evicts, and the tool row carries the eviction note.
  5. run_subagent: same engine + different model evicts (always), same model
     does not, a different engine does not.
  6. Frontend source checks: SettingsModal evict select + vram_mb field,
     App.jsx payload keys.

Run:  XDG_DATA_HOME=$(mktemp -d) APPDATA=$(mktemp -d) .venv/Scripts/python.exe report/report/repro-vram-evict.py
"""
import asyncio
import base64
import json
import os
import struct
import sys
import tempfile
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="su1ra-vram-")
os.environ["XDG_DATA_HOME"] = TMP
os.environ["APPDATA"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

import store  # noqa: E402
store.init_db()

import agent_loop  # noqa: E402
import diffusion  # noqa: E402
import main  # noqa: E402
import vram  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL "), name, extra)
    if not cond:
        fails.append(name)


client = TestClient(main.app)


# ---- stub diffusion server -------------------------------------------------
def make_png(w, h):
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    raw = (b"\x00" + b"\x00\x00\x00" * w) * h
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


PNG = make_png(64, 64)


class StubHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        self.rfile.read(n)
        body = json.dumps({"data": [{"b64_json": base64.b64encode(PNG).decode()}]}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), StubHandler)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}/v1"


# ---- spy engine ------------------------------------------------------------
class SpyEngine:
    """Minimal engine: verb_caps advertises unload and records every call."""
    name = "spy"

    def __init__(self, base_url=""):
        self.base_url = base_url
        self.unloaded = []

    def verb_caps(self):
        return {"unload": True}

    async def unload(self, model):
        self.unloaded.append(model)
        return True

    async def stream_chat(self, *args, **kwargs):
        yield {"delta": "hi"}


def make_ctx(engine, model="orch-model", conv=None):
    if conv is None:
        conv = store.create_conversation(title="vram", model=model)
        conv = conv["id"] if isinstance(conv, dict) else conv
    return agent_loop.ToolContext(
        conversation_id=conv, model=model, engine=engine, sys_prompt="",
        temperature=0.7, context_length=0, think=None, tools=None,
        armed={"generate_image", "call_subagent"}, tool_names=frozenset({"generate_image", "call_subagent"}),
        code_mode=False,
    )


def set_profile(**over):
    p = {"label": "LocalSD", "kind": "openai_images", "base_url": BASE, "model": "", "vram_mb": 0}
    p.update(over)
    r = client.patch("/api/settings", json={"diffusion_profiles": [p]})
    assert r.status_code == 200, r.text
    return p


# ---- 1. settings -----------------------------------------------------------
print("\n== settings ==")
for mode in ("auto", "always", "never"):
    r = client.patch("/api/settings", json={"evict_orchestrator": mode})
    check(f"PATCH evict_orchestrator={mode}", r.status_code == 200, r.text[:120])
    check(f"GET evict_orchestrator={mode}", client.get("/api/settings").json()["evict_orchestrator"] == mode)
r = client.patch("/api/settings", json={"evict_orchestrator": "sometimes"})
check("422 junk evict_orchestrator", r.status_code == 422, r.text[:120])
r = client.patch("/api/settings", json={"evict_orchestrator": ""})
check("422 empty evict_orchestrator", r.status_code == 422, r.text[:120])
store.set_setting("evict_orchestrator", "garbage")
check("junk setting degrades to auto", vram.evict_mode() == "auto")
store.set_setting("evict_orchestrator", "always")

r = client.patch("/api/settings", json={"vram_budget_mb": 8192})
check("PATCH vram_budget_mb=8192", r.status_code == 200, r.text[:120])
check("GET vram_budget_mb=8192", client.get("/api/settings").json()["vram_budget_mb"] == 8192)
check("vram_budget_mb() reads the setting", vram.vram_budget_mb() == 8192)
for bad in (-1, 1024 * 1024 + 1):
    r = client.patch("/api/settings", json={"vram_budget_mb": bad})
    check(f"422 vram_budget_mb={bad}", r.status_code == 422, r.text[:120])
r = client.patch("/api/settings", json={"vram_budget_mb": "lots"})
check("422 non-numeric vram_budget_mb", r.status_code == 422, r.text[:120])
r = client.patch("/api/settings", json={"vram_budget_mb": 0})
check("vram_budget_mb=0 accepted (auto)", r.status_code == 200 and vram.vram_budget_mb() == 0)
check("effective_budget_mb 0 when VRAM unknown",
      vram.effective_budget_mb() == max(0, vram.total_vram_mb() - vram.HEADROOM_MB))

# ---- 2. profile vram_mb ----------------------------------------------------
print("\n== profile vram_mb ==")
set_profile(vram_mb=6144)
got = client.get("/api/settings").json()["diffusion_profiles"][0]
check("profile vram_mb round-trip", got.get("vram_mb") == 6144, str(got))
set_profile()
got = client.get("/api/settings").json()["diffusion_profiles"][0]
check("profile vram_mb defaults to 0", got.get("vram_mb") == 0, str(got))
for bad in (-5, diffusion.MAX_VRAM_MB + 1):
    r = client.patch("/api/settings", json={"diffusion_profiles": [
        {"label": "X", "kind": "openai_images", "base_url": BASE, "vram_mb": bad}]})
    check(f"422 profile vram_mb={bad}", r.status_code == 422, r.text[:120])
r = client.patch("/api/settings", json={"diffusion_profiles": [
    {"label": "X", "kind": "openai_images", "base_url": BASE, "vram_mb": "big"}]})
check("422 non-numeric profile vram_mb", r.status_code == 422, r.text[:120])
set_profile(vram_mb=6144)
check("listing carries vram", "vram: 6144 MB" in diffusion.diffusion_profiles_text())
set_profile()

# ---- 3. decide() -----------------------------------------------------------
print("\n== decide ==")
check("never -> no evict", vram.decide("never", budget_mb=1, orchestrator_mb=9999, incoming_mb=9999)[0] is False)
check("always -> evict", vram.decide("always", budget_mb=99999, orchestrator_mb=1, incoming_mb=1)[0] is True)
check("auto fits -> no evict", vram.decide("auto", budget_mb=16000, orchestrator_mb=8000, incoming_mb=6000)[0] is False)
check("auto exceeds -> evict", vram.decide("auto", budget_mb=12000, orchestrator_mb=8000, incoming_mb=6000)[0] is True)
check("auto no budget -> no evict", vram.decide("auto", budget_mb=0, orchestrator_mb=8000, incoming_mb=6000)[0] is False)
check("remote -> no evict", vram.decide("always", local=False)[0] is False)
check("reason names the budget", "budget" in vram.decide("auto", budget_mb=12000, orchestrator_mb=8000, incoming_mb=6000)[1])
for url, want in (("http://127.0.0.1:8080/v1", True), ("http://localhost:7860", True),
                  ("http://192.168.1.9:8080/v1", True), ("http://10.0.0.5/v1", True),
                  ("http://gpubox:8080/v1", True), ("https://api.openai.com/v1", False),
                  ("https://images.example.com/v1", False), ("", True)):
    check(f"is_local_url({url or 'empty'}) == {want}", vram.is_local_url(url) is want)
check("engine_is_local(spy localhost)", vram.engine_is_local(SpyEngine("http://127.0.0.1:8080/v1")) is True)
check("engine_is_local(spy cloud)", vram.engine_is_local(SpyEngine("https://api.example.com/v1")) is False)

# ---- 4. e2e generate_image ------------------------------------------------
print("\n== generate_image e2e ==")


def run_image(engine, ctx, profile_label="LocalSD"):
    return asyncio.run(agent_loop.execute_tool(
        "generate_image", {"prompt": "a red cube", "profile": profile_label}, ctx))


store.set_setting("evict_orchestrator", "always")
eng = SpyEngine()
ctx = make_ctx(eng)
out = run_image(eng, ctx)
check("always: image ok", out.result_text.startswith("[image ok]"), out.result_text[:120])
check("always: unload called once", eng.unloaded == ["orch-model"], str(eng.unloaded))
check("always: note in tool row", "orchestrator evicted" in out.result_text, out.result_text[:160])
check("always: result carries the image", out.result.get("image", {}).get("filename", "").startswith("generated-"))

store.set_setting("evict_orchestrator", "never")
eng = SpyEngine()
out = run_image(eng, make_ctx(eng))
check("never: no unload", eng.unloaded == [], str(eng.unloaded))
check("never: no note", "orchestrator evicted" not in out.result_text)

store.set_setting("evict_orchestrator", "auto")
store.set_setting("vram_budget_mb", "1000")
set_profile(vram_mb=9000)
eng = SpyEngine()
out = run_image(eng, make_ctx(eng))
check("auto over budget: unload called", eng.unloaded == ["orch-model"], str(eng.unloaded))
check("auto over budget: note", "orchestrator evicted" in out.result_text)

store.set_setting("vram_budget_mb", "100000")
eng = SpyEngine()
out = run_image(eng, make_ctx(eng))
check("auto fits: no unload", eng.unloaded == [], str(eng.unloaded))
check("auto fits: no note", "orchestrator evicted" not in out.result_text)

store.set_setting("evict_orchestrator", "always")
store.set_setting("vram_budget_mb", "0")
set_profile(base_url="https://images.example.com/v1", vram_mb=9000)
eng = SpyEngine()
out = run_image(eng, make_ctx(eng))
check("remote profile: no unload", eng.unloaded == [], str(eng.unloaded))
check("remote profile: no note", "orchestrator evicted" not in out.result_text)
set_profile()

# ---- 5. run_subagent ------------------------------------------------------
print("\n== run_subagent ==")


def run_sub(engine, ctx, model):
    box = {}
    agen = agent_loop.run_subagent({"task": "say hi", "model": model}, ctx, box)
    events = []

    async def drive():
        async for ev in agen:
            events.append(ev)
    asyncio.run(drive())
    return box.get("outcome"), events


store.set_setting("evict_orchestrator", "always")
eng = SpyEngine()
ctx = make_ctx(eng, model="orch-model")
out, events = run_sub(eng, ctx, "other-model")
check("subagent different model: unload called", eng.unloaded == ["orch-model"], str(eng.unloaded))
check("subagent note in result", "orchestrator evicted" in out.result_text, out.result_text[:160])

eng = SpyEngine()
ctx = make_ctx(eng, model="orch-model")
out, events = run_sub(eng, ctx, "orch-model")
check("subagent same model: no unload", eng.unloaded == [], str(eng.unloaded))
check("subagent same model: no note", "orchestrator evicted" not in out.result_text)

eng = SpyEngine()
ctx = make_ctx(eng, model="orch-model")
other = SpyEngine()
ctx2 = agent_loop.ToolContext(**{**ctx.__dict__, "engine": eng})
note = asyncio.run(vram.evict_for_subagent(ctx2, other, "other-model"))
check("subagent different engine: no evict", note == "" and eng.unloaded == [], str(eng.unloaded))

store.set_setting("evict_orchestrator", "never")
eng = SpyEngine()
ctx = make_ctx(eng, model="orch-model")
out, events = run_sub(eng, ctx, "other-model")
check("subagent never: no unload", eng.unloaded == [], str(eng.unloaded))
store.set_setting("evict_orchestrator", "auto")

# ---- 6. frontend source ---------------------------------------------------
print("\n== frontend source ==")
root = Path(__file__).resolve().parents[2]
sm = (root / "frontend/src/components/SettingsModal.jsx").read_text(encoding="utf-8")
app = (root / "frontend/src/App.jsx").read_text(encoding="utf-8")
check("SettingsModal evict select", 'value="always"' in sm and 'value="never"' in sm and "evictOrchestrator" in sm)
check("SettingsModal vram_mb field", "vram_mb" in sm and "VRAM footprint" in sm)
check("SettingsModal budget field", "vramBudget" in sm and "VRAM budget" in sm)
check("SettingsModal payload keys", "evictOrchestrator: evictMode" in sm and "vramBudgetMb:" in sm)
check("App.jsx payload keys", "evict_orchestrator: evictOrchestrator" in app and "vram_budget_mb: vramBudgetMb" in app)
check("App.jsx settings state", "evictMode: settingsRes.evict_orchestrator" in app)

srv.shutdown()
print("\n%d FAIL" % len(fails))
for f in fails:
    print("  -", f)
sys.exit(1 if fails else 0)
