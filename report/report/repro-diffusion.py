"""Repro: Diffusion server integration — Phase 0 (diffusion_profiles + openai_images).

Covers:
  1. Registration: registry row (everywhere, disableable), TOOLS schema,
     EVERYWHERE_TOOLS, armed in casual + build, disabled_tools filtering +
     tier-gate refusal.
  2. Profile validation via PATCH /api/settings: 422s (non-list, >20, missing
     label, duplicate label case-insensitive, bad kind, non-http base_url),
     caps (label/description/model/api_key/workflow), GET round-trip, corrupt
     setting degrades to [].
  3. inject_diffusion_profiles (copy, TOOLS never mutated) + profile listing
     text + resolve_diffusion_profile (case-insensitive, teaching error,
     single-profile auto-pick, multiple-profiles error, none-configured error).
  4. openai_images adapter against a local stub HTTP server: request shape
     (path, Authorization, prompt/model/size/n/response_format/steps/cfg_scale/
     seed/negative_prompt), b64_json decode -> PNG bytes + dims, HTTP 500,
     non-JSON, url-instead-of-b64, non-image bytes, oversized image, timeout,
     unreachable server, non-openai_images kinds, empty base_url.
  5. execute_tool end-to-end: attachment stored (DATA_DIR/attachments, kind
     image), GET /api/attachments/{id}, result format ([image ok] header +
     markdown link), size/steps/cfg/seed clamps, unknown profile teaching
     error, missing/too-long prompt, Phase 1 args rejected clearly, kind
     a1111/comfy error.
  6. run_tool_loop: two generate_image calls in one round -> generated-1.png /
     generated-2.png, [image 1] / [image 2], attachments linked to the tool
     rows with idx 1 / 2; /api/chat wire: tool_start + tool events, profile
     listing injected into the generate_image description, casual guidance
     names generate_image only when armed, build directive carries the image
     note, disabled tool not offered and not named.
  7. Probe endpoint POST /api/diffusion/test: openai_images GET /models (auth
     header, model found/not listed, 404 fallback to root, HTTP 500, non-JSON),
     unreachable server, a1111 + comfy cheap GET probes with honest phase notes,
     422s (non-http url, empty url, unknown kind).
  8. Frontend source checks: ChatView ImageBlock + img override, SettingsModal
     diffusion section + validDiffProfiles draft filter, App.jsx payload,
     EngineIntro [ test ] button + reachable/unreachable labels.

Run:  XDG_DATA_HOME=$(mktemp -d) APPDATA=$(mktemp -d) .venv/Scripts/python.exe report/report/repro-diffusion.py
"""
import asyncio
import base64
import json
import os
import re
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="su1ra-diffusion-")
os.environ["XDG_DATA_HOME"] = TMP
os.environ["APPDATA"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

import store  # noqa: E402
store.init_db()

import agent_loop  # noqa: E402
import diffusion  # noqa: E402
import main  # noqa: E402
import ollama  # noqa: E402
import tool_registry  # noqa: E402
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
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


STUB = {"mode": "ok", "requests": [], "png": b"", "gets": [], "get_mode": "ok", "sd_state": "configured"}


class StubHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        STUB["gets"].append({"path": self.path, "headers": dict(self.headers)})
        mode = STUB["get_mode"]
        if mode == "404models" and (self.path.endswith("/models")
                                    or self.path.endswith("/sdcpp/v1/models/status")):
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"not found")
            return
        if mode == "500":
            self.send_response(500)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"boom: probe failed")
            return
        if mode == "badjson":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"<html>not json</html>")
            return
        if self.path.endswith("/sdcpp/v1/models/status"):
            payload = {
                "error": None,
                "models": {"diffusion_model": "diffusion_models/z-image-turbo-Q4_K_M.gguf",
                           "llm": "text_encoders/Qwen3-4B-Q4_K_M.gguf",
                           "vae": "vae/diffusion_pytorch_model.safetensors"},
                "recipe": "z-image-turbo",
                "state": STUB.get("sd_state", "configured"),
            }
        elif self.path.endswith("/sdcpp/v1/recipes"):
            payload = {"errors": [], "recipes": [
                {"id": "z-image-turbo", "name": "Z-Image Turbo",
                 "defaults": {"cfg_scale": 1, "height": 1024, "sampling_method": "euler",
                              "steps": 9, "width": 1024}},
                {"id": "other", "name": "Other", "defaults": {"steps": 20}},
            ]}
        elif self.path.endswith("/models"):
            payload = {"object": "list", "data": [{"id": "sdxl-test"}, {"id": "other-model"}]}
        elif self.path.endswith("/sdapi/v1/sd-models"):
            payload = [{"title": "sdxl-test"}]
        elif self.path.endswith("/system_stats"):
            payload = {"system": {"comfyui_version": "0.3.0"}}
        else:
            payload = {"ok": True}
        out = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            body = {}
        STUB["requests"].append({"path": self.path, "headers": dict(self.headers), "body": body})
        mode = STUB["mode"]
        if mode == "slow":
            time.sleep(1.5)
            mode = "ok"
        if mode == "http500":
            self.send_response(500)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"boom: model not loaded")
            return
        if mode == "http503":
            out = json.dumps({"code": "model_not_loaded",
                              "error": "No current model is configured"}).encode()
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        if mode == "http404empty":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if mode == "badjson":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"<html>not json</html>")
            return
        if mode == "nob64":
            payload = {"data": [{"url": "http://127.0.0.1/x.png"}]}
        elif mode == "notimage":
            payload = {"data": [{"b64_json": base64.b64encode(b"hello world").decode()}]}
        elif mode == "big":
            payload = {"data": [{"b64_json": base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"x" * 500).decode()}]}
        else:
            try:
                w, h = (int(x) for x in str(body.get("size") or "64x64").lower().split("x"))
            except Exception:
                w, h = 64, 64
            w, h = max(1, min(w, 2048)), max(1, min(h, 2048))
            STUB["png"] = make_png(w, h)
            payload = {"created": 1, "data": [{"b64_json": base64.b64encode(STUB["png"]).decode()}]}
        out = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


srv = ThreadingHTTPServer(("127.0.0.1", 0), StubHandler)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}/v1"

_s = socket.socket()
_s.bind(("127.0.0.1", 0))
DEAD_PORT = _s.getsockname()[1]
_s.close()


def last_req():
    return STUB["requests"][-1] if STUB["requests"] else {}


def reset_stub(mode="ok"):
    STUB["mode"] = mode
    STUB["get_mode"] = "ok"
    STUB["sd_state"] = "configured"
    STUB["requests"].clear()
    STUB["gets"].clear()


def profile(label="LocalSD", kind="openai_images", base_url=None, model="sdxl-test", api_key="sk-test", **kw):
    p = {"label": label, "kind": kind, "base_url": BASE if base_url is None else base_url,
         "model": model, "workflow": "", "api_key": api_key, "description": ""}
    p.update(kw)
    return p


# ---- 1. registry + tool schema --------------------------------------------
row = tool_registry.entry("generate_image")
check("registry row: generate_image exists, tool, everywhere, disableable",
      row is not None and row["kind"] == "tool" and row["tier"] == "everywhere"
      and row["can_disable"] is True and row["modes"] == ["casual", "build"], str(row))
tool_names = [t["function"]["name"] for t in main.TOOLS]
check("TOOLS has generate_image", "generate_image" in tool_names)
check("EVERYWHERE_TOOLS has generate_image",
      any(t["function"]["name"] == "generate_image" for t in main.EVERYWHERE_TOOLS))
check("_TOOL_NAMES has generate_image", "generate_image" in main._TOOL_NAMES)
schema = next(t["function"] for t in main.TOOLS if t["function"]["name"] == "generate_image")
props = schema["parameters"]["properties"]
check("schema: required is ['prompt']", schema["parameters"]["required"] == ["prompt"])
check("schema: prompt/negative_prompt/width/height/steps/cfg/seed/profile present",
      all(k in props for k in ("prompt", "negative_prompt", "width", "height", "steps", "cfg", "seed", "profile")),
      str(sorted(props)))
check("schema: Phase 1 args (reference/strength/mask/save_to) NOT in schema",
      not any(k in props for k in ("reference", "strength", "mask", "save_to")))
casual_tools = {t["function"]["name"] for t in tool_registry.armed_tools(False, main.TOOLS, main.EVERYWHERE_TOOLS)}
build_tools = {t["function"]["name"] for t in tool_registry.armed_tools(True, main.TOOLS, main.EVERYWHERE_TOOLS)}
check("armed in casual and build", "generate_image" in casual_tools and "generate_image" in build_tools)
resp = client.patch("/api/settings", json={"disabled_tools": ["generate_image"]})
check("disabled_tools accepts generate_image", resp.status_code == 200, resp.text[:120])
check("disabled generate_image is filtered out of casual + build",
      "generate_image" not in {t["function"]["name"] for t in tool_registry.armed_tools(False, main.TOOLS, main.EVERYWHERE_TOOLS)}
      and "generate_image" not in {t["function"]["name"] for t in tool_registry.armed_tools(True, main.TOOLS, main.EVERYWHERE_TOOLS)})
client.patch("/api/settings", json={"disabled_tools": []})

# ---- 2. profile validation via /api/settings ------------------------------
r = client.get("/api/settings").json()
check("GET /api/settings has diffusion_profiles []", r.get("diffusion_profiles") == [], str(r.get("diffusion_profiles")))
resp = client.patch("/api/settings", json={"diffusion_profiles": "nope"})
check("PATCH non-list -> 422", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"diffusion_profiles": [profile(f"P{i}") for i in range(21)]})
check("PATCH >20 profiles -> 422", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"diffusion_profiles": [{"kind": "openai_images", "base_url": BASE}]})
check("PATCH missing label -> 422", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"diffusion_profiles": [profile("LocalSD"), profile("localsd")]})
check("PATCH duplicate label (case-insensitive) -> 422", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"diffusion_profiles": [profile("LocalSD", kind="dalle")]})
check("PATCH bad kind -> 422", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"diffusion_profiles": [profile("LocalSD", kind="")]})
check("PATCH empty kind -> 422", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"diffusion_profiles": [profile("LocalSD", base_url="ftp://x")]})
check("PATCH non-http base_url -> 422", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"diffusion_profiles": ["not-an-object"]})
check("PATCH non-object profile -> 422", resp.status_code == 422, str(resp.status_code))
check("rejected PATCHes left diffusion_profiles []",
      client.get("/api/settings").json().get("diffusion_profiles") == [])

long_p = profile("  LocalSD  ", kind="OpenAI_Images", base_url=f"  {BASE}  ",
                 model="m" * 250, api_key="k" * 600, description="d" * 250, workflow="w" * 25000)
resp = client.patch("/api/settings", json={"diffusion_profiles": [long_p]})
got = client.get("/api/settings").json().get("diffusion_profiles") or []
check("PATCH valid profile accepted + GET round-trips", resp.status_code == 200 and len(got) == 1, resp.text[:160])
if got:
    g = got[0]
    check("cleaned: label trimmed, kind lowercased, base_url trimmed",
          g["label"] == "LocalSD" and g["kind"] == "openai_images" and g["base_url"] == BASE, str(g)[:160])
    check("caps: model 200, api_key 500, description 200, workflow 20000",
          len(g["model"]) == 200 and len(g["api_key"]) == 500 and len(g["description"]) == 200
          and len(g["workflow"]) == 20000, f"{len(g['model'])}/{len(g['api_key'])}/{len(g['description'])}/{len(g['workflow'])}")
resp = client.patch("/api/settings", json={"diffusion_profiles": [profile("LocalSD", base_url="")]})
got = client.get("/api/settings").json().get("diffusion_profiles") or []
check("PATCH allows an empty base_url (call-time teaching error instead)",
      resp.status_code == 200 and got and got[0]["base_url"] == "", resp.text[:120])
store.set_setting("diffusion_profiles", "{not json")
check("corrupt diffusion_profiles setting degrades to []", diffusion.load_diffusion_profiles() == [])
store.set_setting("diffusion_profiles", json.dumps([{"label": "X", "kind": "bogus"}]))
check("invalid stored diffusion_profiles degrades to []", diffusion.load_diffusion_profiles() == [])
client.patch("/api/settings", json={"diffusion_profiles": []})

# ---- 3. inject + resolve + text -------------------------------------------
client.patch("/api/settings", json={"diffusion_profiles": [
    profile("LocalSD", description="fast SDXL box for photos"),
    profile("Flux", base_url="http://127.0.0.1:9999/v1", model="flux-dev", api_key=""),
]})
text = diffusion.diffusion_profiles_text()
check("profiles text lists labels, kind, server, model, description",
      "LocalSD" in text and "Flux" in text and "kind: openai_images" in text
      and f"server: {BASE}" in text and "model: sdxl-test" in text
      and "fast SDXL box for photos" in text, text[:200])
orig_desc = next(t["function"]["description"] for t in main.TOOLS if t["function"]["name"] == "generate_image")
injected = diffusion.inject_diffusion_profiles(main.TOOLS)
inj_desc = next(t["function"]["description"] for t in injected if t["function"]["name"] == "generate_image")
check("inject_diffusion_profiles appends the listing to generate_image only",
      "LocalSD" in inj_desc and "Flux" in inj_desc and "Configured diffusion profiles" in inj_desc
      and all(t["function"]["description"] == o["function"]["description"]
              for t, o in zip(injected, main.TOOLS) if t["function"]["name"] != "generate_image"))
check("inject_diffusion_profiles returns a copy — TOOLS untouched",
      next(t["function"]["description"] for t in main.TOOLS if t["function"]["name"] == "generate_image") == orig_desc)
check("inject with no profiles returns the list unchanged",
      diffusion.inject_diffusion_profiles(main.TOOLS) is not main.TOOLS)
client.patch("/api/settings", json={"diffusion_profiles": []})
check("inject with no profiles configured returns tools unchanged",
      diffusion.inject_diffusion_profiles(main.TOOLS) is main.TOOLS)
client.patch("/api/settings", json={"diffusion_profiles": [profile("LocalSD"), profile("Flux", base_url="http://127.0.0.1:9999/v1")]})
try:
    p = diffusion.resolve_diffusion_profile({"profile": "localsd"})
    check("resolve: case-insensitive label match", p["label"] == "LocalSD", str(p.get("label")))
except ValueError as exc:
    check("resolve: case-insensitive label match", False, str(exc))
try:
    diffusion.resolve_diffusion_profile({"profile": "Nope"})
    check("resolve: unknown label raises", False)
except ValueError as exc:
    check("resolve: unknown label teaching error lists labels",
          "no diffusion profile named 'Nope'" in str(exc) and "LocalSD, Flux" in str(exc), str(exc))
try:
    diffusion.resolve_diffusion_profile({})
    check("resolve: multiple profiles + no arg raises", False)
except ValueError as exc:
    check("resolve: multiple profiles + no arg teaching error lists labels",
          "multiple diffusion profiles" in str(exc) and "LocalSD" in str(exc) and "Flux" in str(exc), str(exc))
client.patch("/api/settings", json={"diffusion_profiles": [profile("OnlyOne")]})
try:
    p = diffusion.resolve_diffusion_profile({})
    check("resolve: single profile auto-picked with no arg", p["label"] == "OnlyOne", str(p.get("label")))
except ValueError as exc:
    check("resolve: single profile auto-picked with no arg", False, str(exc))
client.patch("/api/settings", json={"diffusion_profiles": []})
try:
    diffusion.resolve_diffusion_profile({})
    check("resolve: no profiles raises", False)
except ValueError as exc:
    check("resolve: no profiles teaching error", "no diffusion profiles configured" in str(exc), str(exc))

# ---- 4. openai_images adapter against the stub server ----------------------
prof = profile("LocalSD")
reset_stub()
res = asyncio.run(diffusion.generate_image(prof, prompt="a red fox in snow", negative_prompt="blurry",
                                           width=512, height=768, steps=30, cfg=7.5, seed=42))
req = last_req()
check("adapter: POST {base_url}/images/generations", req.get("path") == "/v1/images/generations", str(req.get("path")))
check("adapter: Authorization Bearer from profile api_key",
      req.get("headers", {}).get("Authorization") == "Bearer sk-test", str(req.get("headers", {}).get("Authorization")))
b = req.get("body", {})
check("adapter: request body (prompt/model/n/size/response_format/steps/cfg_scale/seed/negative_prompt)",
      b.get("prompt") == "a red fox in snow" and b.get("model") == "sdxl-test" and b.get("n") == 1
      and b.get("size") == "512x768" and b.get("response_format") == "b64_json"
      and b.get("steps") == 30 and b.get("cfg_scale") == 7.5 and b.get("seed") == 42
      and b.get("negative_prompt") == "blurry", str(b))
check("adapter: decodes b64_json to PNG bytes", res["ok"] and res["data"] == STUB["png"] and res["mime"] == "image/png"
      and res["ext"] == ".png", f"{len(res.get('data', b''))}b")
check("adapter: PNG dims sniffed from the header (512x768)", res["width"] == 512 and res["height"] == 768,
      f"{res['width']}x{res['height']}")
check("adapter: seed + elapsed + profile returned", res["seed"] == 42 and res["elapsed"] >= 0
      and res["profile"] == "LocalSD", str({k: res[k] for k in ("seed", "elapsed", "profile")}))

reset_stub()
bare = profile("Bare", model="", api_key="")
res2 = asyncio.run(diffusion.generate_image(bare, prompt="a cat"))
b2 = last_req().get("body", {})
check("adapter: minimal call omits model/steps/cfg/seed/negative_prompt, defaults 1024x1024",
      b2.get("size") == "1024x1024" and "model" not in b2 and "steps" not in b2 and "cfg_scale" not in b2
      and "seed" not in b2 and "negative_prompt" not in b2, str(b2))
check("adapter: no Authorization header without api_key",
      "Authorization" not in last_req().get("headers", {}))
check("adapter: no seed in result when none was sent", res2["seed"] is None)
check("adapter: no sampler/scheduler in the body when none was given",
      "sampler" not in b2 and "scheduler" not in b2, str(b2))

# sampler/scheduler: per-call args, profile defaults, and the body fields
reset_stub()
res_s = asyncio.run(diffusion.generate_image(prof, prompt="x", sampler="euler", scheduler="uni_pc"))
b_s = last_req().get("body", {})
check("adapter: per-call sampler/scheduler sent as body fields",
      b_s.get("sampler") == "euler" and b_s.get("scheduler") == "uni_pc", str(b_s))
check("adapter: sampler/scheduler echoed in the result",
      res_s.get("sampler") == "euler" and res_s.get("scheduler") == "uni_pc", str(res_s)[:200])
reset_stub()
prof_smp = profile("Smp", sampler="dpmpp_2m", scheduler="karras")
asyncio.run(diffusion.generate_image(prof_smp, prompt="x"))
b_smp = last_req().get("body", {})
check("adapter: profile sampler/scheduler used as defaults",
      b_smp.get("sampler") == "dpmpp_2m" and b_smp.get("scheduler") == "karras", str(b_smp))
reset_stub()
asyncio.run(diffusion.generate_image(prof_smp, prompt="x", sampler="euler"))
b_ovr = last_req().get("body", {})
check("adapter: per-call sampler overrides the profile default (scheduler stays)",
      b_ovr.get("sampler") == "euler" and b_ovr.get("scheduler") == "karras", str(b_ovr))
try:
    diffusion.clean_diffusion_profiles([profile("Bad", sampler="s" * 100)])
    check("profile sampler cap -> ValueError", False)
except ValueError as exc:
    check("profile sampler cap -> ValueError (max 60)", "sampler is too long" in str(exc), str(exc))
try:
    diffusion.clean_diffusion_profiles([profile("Bad", scheduler="s" * 100)])
    check("profile scheduler cap -> ValueError", False)
except ValueError as exc:
    check("profile scheduler cap -> ValueError (max 60)", "scheduler is too long" in str(exc), str(exc))
cleaned_s = diffusion.clean_diffusion_profiles([profile("S", sampler=" euler ", scheduler=" karras ")])[0]
check("profile sampler/scheduler trimmed + default empty",
      cleaned_s.get("sampler") == "euler" and cleaned_s.get("scheduler") == "karras"
      and diffusion.clean_diffusion_profiles([profile("S")])[0].get("sampler") == ""
      and diffusion.clean_diffusion_profiles([profile("S")])[0].get("scheduler") == "", str(cleaned_s))
store.set_setting("diffusion_profiles", json.dumps([profile("S", sampler="euler", scheduler="uni_pc")]))
check("profiles text shows sampler + scheduler when set",
      "sampler: euler" in diffusion.diffusion_profiles_text()
      and "scheduler: uni_pc" in diffusion.diffusion_profiles_text(), diffusion.diffusion_profiles_text()[:200])

reset_stub("http500")
try:
    asyncio.run(diffusion.generate_image(prof, prompt="x"))
    check("adapter: HTTP 500 raises DiffusionError", False)
except diffusion.DiffusionError as exc:
    check("adapter: HTTP 500 raises DiffusionError with status + body",
          "HTTP 500" in str(exc) and "model not loaded" in str(exc), str(exc))
reset_stub("http404empty")
try:
    asyncio.run(diffusion.generate_image(prof, prompt="x"))
    check("adapter: HTTP 404 (empty body) raises DiffusionError", False)
except diffusion.DiffusionError as exc:
    check("adapter: HTTP 404 empty body names the endpoint + reason + base_url hint",
          "HTTP 404" in str(exc) and "no OpenAI images endpoint" in str(exc)
          and "/v1/images/generations" in str(exc) and "base_url" in str(exc), str(exc))
reset_stub("badjson")
try:
    asyncio.run(diffusion.generate_image(prof, prompt="x"))
    check("adapter: non-JSON raises DiffusionError", False)
except diffusion.DiffusionError as exc:
    check("adapter: non-JSON raises DiffusionError", "non-JSON" in str(exc), str(exc))
reset_stub("nob64")
try:
    asyncio.run(diffusion.generate_image(prof, prompt="x"))
    check("adapter: url-instead-of-b64 raises DiffusionError", False)
except diffusion.DiffusionError as exc:
    check("adapter: url-instead-of-b64 raises DiffusionError", "URL instead of b64_json" in str(exc), str(exc))
reset_stub("notimage")
try:
    asyncio.run(diffusion.generate_image(prof, prompt="x"))
    check("adapter: non-image bytes raise DiffusionError", False)
except diffusion.DiffusionError as exc:
    check("adapter: non-image bytes raise DiffusionError", "not a recognised image" in str(exc), str(exc))
reset_stub("big")
_old_cap = diffusion.MAX_IMAGE_BYTES
diffusion.MAX_IMAGE_BYTES = 100
try:
    asyncio.run(diffusion.generate_image(prof, prompt="x"))
    check("adapter: oversized image raises DiffusionError", False)
except diffusion.DiffusionError as exc:
    check("adapter: oversized image raises DiffusionError", "too large" in str(exc), str(exc))
finally:
    diffusion.MAX_IMAGE_BYTES = _old_cap
reset_stub("slow")
try:
    asyncio.run(diffusion.generate_image(prof, prompt="x", timeout=1.0))
    check("adapter: timeout raises DiffusionError", False)
except diffusion.DiffusionError as exc:
    check("adapter: timeout raises DiffusionError", "did not answer within 1s" in str(exc), str(exc))
reset_stub()
# per-profile timeout_s: a slow local GPU can take minutes — the profile
# raises the budget (0 = default 180s, cap 3600s)
slow_prof = profile("SlowGPU", timeout_s=2)
reset_stub("slow")
try:
    r_slow = asyncio.run(diffusion.generate_image(slow_prof, prompt="x"))
    check("adapter: profile timeout_s raises the budget (2s budget, 1.5s render succeeds)",
          r_slow["ok"] and r_slow["elapsed"] >= 1.5, str(r_slow.get("elapsed")))
except diffusion.DiffusionError as exc:
    check("adapter: profile timeout_s raises the budget", False, str(exc))
reset_stub()
try:
    diffusion.clean_diffusion_profiles([profile("Bad", timeout_s=99999)])
    check("profile timeout_s cap -> ValueError", False)
except ValueError as exc:
    check("profile timeout_s cap -> ValueError (max 3600)", "timeout_s must be between 0 and 3600" in str(exc), str(exc))
try:
    diffusion.clean_diffusion_profiles([profile("Bad", timeout_s="abc")])
    check("profile timeout_s non-number -> ValueError", False)
except ValueError as exc:
    check("profile timeout_s non-number -> ValueError", "timeout_s must be a number" in str(exc), str(exc))
cleaned_t = diffusion.clean_diffusion_profiles([profile("T", timeout_s=600)])[0]
check("profile timeout_s round-trips (600) + default 0 when absent",
      cleaned_t.get("timeout_s") == 600
      and diffusion.clean_diffusion_profiles([profile("T")])[0].get("timeout_s") == 0, str(cleaned_t))
store.set_setting("diffusion_profiles", json.dumps([profile("T", timeout_s=600)]))
check("profiles text shows the timeout when set",
      "timeout: 600s" in diffusion.diffusion_profiles_text(), diffusion.diffusion_profiles_text()[:200])
# per-profile steps: 0/absent = server default, 1-100, sent when the model
# does not pass its own steps
reset_stub()
asyncio.run(diffusion.generate_image(profile("StepsProf", steps=8), prompt="x"))
b_steps = last_req().get("body", {})
check("adapter: profile steps used as the default when the model passes none",
      b_steps.get("steps") == 8, str(b_steps))
reset_stub()
asyncio.run(diffusion.generate_image(profile("StepsProf", steps=8), prompt="x", steps=20))
b_steps2 = last_req().get("body", {})
check("adapter: per-call steps overrides the profile default",
      b_steps2.get("steps") == 20, str(b_steps2))
reset_stub()
asyncio.run(diffusion.generate_image(profile("NoSteps"), prompt="x"))
check("adapter: no profile steps + no arg -> steps omitted from the body",
      "steps" not in last_req().get("body", {}), str(last_req().get("body", {})))
try:
    diffusion.clean_diffusion_profiles([profile("Bad", steps=500)])
    check("profile steps cap -> ValueError", False)
except ValueError as exc:
    check("profile steps cap -> ValueError (max 100)", "steps must be between 0 and 100" in str(exc), str(exc))
try:
    diffusion.clean_diffusion_profiles([profile("Bad", steps="abc")])
    check("profile steps non-number -> ValueError", False)
except ValueError as exc:
    check("profile steps non-number -> ValueError", "steps must be a number" in str(exc), str(exc))
cleaned_st = diffusion.clean_diffusion_profiles([profile("S", steps=8)])[0]
check("profile steps round-trips (8) + default 0 when absent",
      cleaned_st.get("steps") == 8
      and diffusion.clean_diffusion_profiles([profile("S")])[0].get("steps") == 0, str(cleaned_st))
store.set_setting("diffusion_profiles", json.dumps([profile("S", steps=8)]))
check("profiles text shows steps when set",
      "steps: 8" in diffusion.diffusion_profiles_text(), diffusion.diffusion_profiles_text()[:200])
reset_stub()
# sd-server model status: best-effort probe of /sdcpp/v1/models/status
st = asyncio.run(diffusion.sd_server_status(profile("SD", base_url=BASE)))
check("sd status: reads recipe + models + recipe defaults from /sdcpp/v1/*",
      st and st.get("recipe") == "z-image-turbo" and st.get("state") == "configured"
      and st.get("models", {}).get("diffusion_model", "").endswith("z-image-turbo-Q4_K_M.gguf")
      and st.get("defaults", {}).get("steps") == 9
      and st.get("defaults", {}).get("cfg_scale") == 1
      and st.get("defaults", {}).get("sampling_method") == "euler", str(st))
check("sd status: a base_url with /v1 is stripped back to the server root",
      any(g["path"] == "/sdcpp/v1/models/status" for g in STUB["gets"]), str(STUB["gets"]))
st_text = diffusion.sd_status_text(st)
check("sd status text names recipe + state + model + defaults",
      "recipe z-image-turbo" in st_text and "state configured" in st_text
      and "z-image-turbo-Q4_K_M.gguf" in st_text and "steps 9" in st_text
      and "cfg 1" in st_text and "sampler euler" in st_text, st_text)
reset_stub()
STUB["get_mode"] = "404models"
check("sd status: a non-sd-server (404) returns None, never raises",
      asyncio.run(diffusion.sd_server_status(profile("Other", base_url=BASE))) is None)
reset_stub()
# 503 model_not_loaded: sd-server status says not configured -> clear message
reset_stub("http503")
STUB["sd_state"] = "unconfigured"
try:
    asyncio.run(diffusion.generate_image(profile("SD", base_url=BASE), prompt="x"))
    check("adapter: 503 model_not_loaded -> clear no-model-loaded error", False)
except diffusion.DiffusionError as exc:
    check("adapter: 503 model_not_loaded -> clear no-model-loaded error",
          "no model loaded" in str(exc) and "state unconfigured" in str(exc), str(exc)[:200])
reset_stub()
try:
    asyncio.run(diffusion.generate_image(profile("Dead", base_url=f"http://127.0.0.1:{DEAD_PORT}/v1"), prompt="x"))
    check("adapter: unreachable server raises DiffusionError", False)
except diffusion.DiffusionError as exc:
    check("adapter: unreachable server raises DiffusionError", "could not reach" in str(exc), str(exc)[:120])
try:
    asyncio.run(diffusion.generate_image(profile("A1111", kind="a1111"), prompt="x"))
    check("adapter: a1111 kind raises not-implemented error", False)
except diffusion.DiffusionError as exc:
    check("adapter: a1111 kind raises not-implemented error",
          "only 'openai_images' is implemented" in str(exc) and "a1111" in str(exc), str(exc))
try:
    asyncio.run(diffusion.generate_image(profile("Comfy", kind="comfy"), prompt="x"))
    check("adapter: comfy kind raises not-implemented error", False)
except diffusion.DiffusionError as exc:
    check("adapter: comfy kind raises not-implemented error", "only 'openai_images' is implemented" in str(exc), str(exc))
try:
    asyncio.run(diffusion.generate_image(profile("NoUrl", base_url=""), prompt="x"))
    check("adapter: empty base_url raises teaching error", False)
except diffusion.DiffusionError as exc:
    check("adapter: empty base_url raises teaching error", "has no base_url" in str(exc), str(exc))

# ---- 5. execute_tool end-to-end -------------------------------------------
client.patch("/api/settings", json={"diffusion_profiles": [
    profile("LocalSD", description="fast SDXL box"),
    profile("A1111", kind="a1111", base_url="http://127.0.0.1:7860"),
]})


def make_ctx(cid, code_mode=False, tools=None, armed=None):
    if tools is None:
        tools = tool_registry.armed_tools(code_mode, main.TOOLS, main.EVERYWHERE_TOOLS)
    if armed is None:
        armed = {t["function"]["name"] for t in tools}
    return agent_loop.ToolContext(
        conversation_id=cid, model="stub-model", engine=None, sys_prompt="", temperature=0.7,
        context_length=0, think=None, tools=tools, armed=set(armed),
        tool_names=main._TOOL_NAMES, code_mode=code_mode,
    )


conv = store.create_conversation(model="stub-model", title="diff-e2e", code_mode=False)
cid = conv["id"]
ctx = make_ctx(cid)
reset_stub()
out = asyncio.run(agent_loop.execute_tool("generate_image", {
    "prompt": "a red fox in snow", "width": 512, "height": 768, "steps": 30, "cfg": 7.5,
    "seed": 42, "profile": "LocalSD",
}, ctx))
lines = out.result_text.split("\n")
check("execute_tool: exit 0 + [image ok] header",
      out.result and out.result.get("exit") == 0 and lines[0].startswith("[image ok] generated-1.png · 512x768 · "),
      lines[0])
check("execute_tool: header carries seed + [image 1] label",
      "seed 42" in lines[0] and "[image 1]" in lines[0], lines[0])
m = None
for ln in lines[1:]:
    m = re.match(r"^!\[generated-1\.png\]\(/api/attachments/(\d+)\)$", ln)
    if m:
        break
check("execute_tool: markdown link line with the attachment id", m is not None, lines[1] if len(lines) > 1 else "")
aid = int(m.group(1)) if m else 0
ref = store.get_attachment(aid) if aid else None
check("execute_tool: attachment row is kind image / image/png / generated-1.png in this conversation",
      ref is not None and ref["kind"] == "image" and ref["mime"] == "image/png"
      and ref["filename"] == "generated-1.png" and ref["conversation_id"] == cid, str(ref)[:200])
check("execute_tool: attachment file on disk == stub PNG bytes",
      ref is not None and Path(ref["path"]).is_file() and Path(ref["path"]).read_bytes() == STUB["png"])
resp = client.get(f"/api/attachments/{aid}")
check("GET /api/attachments/{id} serves the image", resp.status_code == 200
      and resp.headers.get("content-type", "").startswith("image/png") and resp.content == STUB["png"])
check("execute_tool: result dict carries the image metadata",
      out.result.get("image", {}).get("attachment_id") == aid
      and out.result["image"].get("width") == 512 and out.result["image"].get("seed") == 42
      and out.result["image"].get("profile") == "LocalSD", str(out.result.get("image")))

reset_stub()
out = asyncio.run(agent_loop.execute_tool("generate_image", {
    "prompt": "clamp me", "width": 99999, "height": 1, "steps": 500, "cfg": 999, "seed": -5,
    "profile": "LocalSD",
}, ctx))
b = last_req().get("body", {})
check("clamps: width 99999 -> 2048, height 1 -> 64", b.get("size") == "2048x64", str(b.get("size")))
check("clamps: steps 500 -> 100, cfg 999 -> 30", b.get("steps") == 100 and b.get("cfg_scale") == 30.0, str(b))
check("clamps: negative seed treated as random (omitted from the request)",
      "seed" not in b and "seed" not in out.result_text.split("\n")[0], out.result_text.split("\n")[0])
reset_stub()
out = asyncio.run(agent_loop.execute_tool("generate_image", {
    "prompt": "styled", "sampler": "euler", "scheduler": "uni_pc", "profile": "LocalSD",
}, ctx))
b_style = last_req().get("body", {})
check("execute_tool: sampler/scheduler args reach the request body",
      b_style.get("sampler") == "euler" and b_style.get("scheduler") == "uni_pc", str(b_style))
check("execute_tool: [image ok] header names sampler + scheduler",
      "sampler euler" in out.result_text.split("\n")[0] and "scheduler uni_pc" in out.result_text.split("\n")[0],
      out.result_text.split("\n")[0])
check("execute_tool: result dict carries sampler/scheduler",
      out.result.get("image", {}).get("sampler") == "euler"
      and out.result.get("image", {}).get("scheduler") == "uni_pc", str(out.result.get("image")))
check("schema: sampler + scheduler args present",
      "sampler" in props and "scheduler" in props, str(sorted(props)))
reset_stub()
asyncio.run(agent_loop.execute_tool("generate_image", {
    "prompt": "tiny", "width": 1, "height": 1, "steps": 0, "profile": "LocalSD",
}, ctx))
b = last_req().get("body", {})
check("clamps: width 1 -> 64, height 1 -> 64, steps 0 -> 1",
      b.get("size") == "64x64" and b.get("steps") == 1, str(b))

out = asyncio.run(agent_loop.execute_tool("generate_image", {"prompt": "x", "profile": "Nope"}, ctx))
check("unknown profile -> teaching error listing labels",
      out.result_text.startswith("[generate_image rejected:") and "no diffusion profile named 'Nope'" in out.result_text
      and "LocalSD, A1111" in out.result_text, out.result_text[:160])
out = asyncio.run(agent_loop.execute_tool("generate_image", {"profile": "LocalSD"}, ctx))
check("missing prompt -> rejected", out.result_text.startswith("[generate_image rejected:") and "'prompt' is required" in out.result_text,
      out.result_text[:120])
out = asyncio.run(agent_loop.execute_tool("generate_image", {"prompt": "x" * 4001, "profile": "LocalSD"}, ctx))
check("prompt too long -> rejected", out.result_text.startswith("[generate_image rejected:") and "too long" in out.result_text,
      out.result_text[:120])
for k, v in (("reference", "image 1"), ("strength", 0.5), ("mask", "mask.png"), ("save_to", "assets/hero.png")):
    out = asyncio.run(agent_loop.execute_tool("generate_image", {"prompt": "x", k: v, "profile": "LocalSD"}, ctx))
    check(f"Phase 1 arg '{k}' rejected clearly",
          out.result_text.startswith("[generate_image rejected:") and f"'{k}' is not supported yet" in out.result_text,
          out.result_text[:140])
out = asyncio.run(agent_loop.execute_tool("generate_image", {"prompt": "x", "profile": "A1111"}, ctx))
check("kind a1111 via execute_tool -> clear not-implemented error",
      out.result_text.startswith("[image error:") and "only 'openai_images' is implemented" in out.result_text,
      out.result_text[:140])
reset_stub("http500")
out = asyncio.run(agent_loop.execute_tool("generate_image", {"prompt": "x", "profile": "LocalSD"}, ctx))
check("server error via execute_tool -> [image error: ... HTTP 500 ...] + exit 1",
      out.result_text.startswith("[image error:") and "HTTP 500" in out.result_text and out.result.get("exit") == 1,
      out.result_text[:140])
check("failed generation carries the prompt-fallback instruction (prompt text + no retry loop)",
      "[fallback:" in out.result_text and "NOT generated" in out.result_text
      and '"x"' in out.result_text and "prompt text" in out.result_text, out.result_text[:300])
reset_stub()

# disabled tool -> tier gate refusal (not executed)
client.patch("/api/settings", json={"disabled_tools": ["generate_image"]})
ctx_off = make_ctx(cid)
out = asyncio.run(agent_loop.execute_tool("generate_image", {"prompt": "x", "profile": "LocalSD"}, ctx_off))
check("disabled generate_image -> tier-gate refusal, nothing generated",
      "is disabled (Extensions → Built-ins)" in out.result_text and len(STUB["requests"]) == 0, out.result_text[:120])
client.patch("/api/settings", json={"disabled_tools": []})

# ---- 6. run_tool_loop + /api/chat wire ------------------------------------
class ScriptEngine:
    name = "stub"

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    async def stream_chat(self, model, messages, system_prompt="", temperature=0.7, num_ctx=0,
                          tools=None, think=None, max_tokens=None):
        self.calls.append({
            "system_prompt": system_prompt,
            "tools": [t["function"]["name"] for t in (tools or [])],
            "descs": {t["function"]["name"]: t["function"].get("description", "") for t in (tools or [])},
        })
        step = self.script.pop(0) if self.script else [{"delta": "fallback"}, {"done": True}]
        for ev in step:
            yield ev


def tool_call(name, args):
    return [{"tool_calls": [{"function": {"name": name, "arguments": args}}]}, {"done": True, "eval_count": 3}]


def answer(text):
    return [{"delta": text}, {"done": True, "eval_count": 5}]


conv2 = store.create_conversation(model="stub-model", title="diff-loop", code_mode=False)
cid2 = conv2["id"]
ctx2 = make_ctx(cid2)
# mirror the chat handler: the offered tools carry the profile listing
ctx2.tools = diffusion.inject_diffusion_profiles(ctx2.tools)
engine = ScriptEngine([
    [{"tool_calls": [
        {"function": {"name": "generate_image", "arguments": {"prompt": "first fox", "profile": "LocalSD"}}},
        {"function": {"name": "generate_image", "arguments": {"prompt": "second fox", "profile": "LocalSD"}}},
    ]}, {"done": True, "eval_count": 3}],
    answer("here are your foxes"),
])
ctx2.engine = engine
reset_stub()


async def run_loop():
    evs = []
    async for ev in agent_loop.run_tool_loop(ctx2, [{"role": "user", "content": "draw two foxes"}]):
        evs.append(ev)
    return evs


evs = asyncio.run(run_loop())
tool_evs = [e["tool"] for e in evs if "tool" in e]
check("loop: two tool events, both generate_image, exit 0",
      len(tool_evs) == 2 and all(t["name"] == "generate_image" and t["exit"] == 0 for t in tool_evs),
      str([(t["name"], t["exit"]) for t in tool_evs]))
check("loop: tool_start events fired for generate_image",
      sum(1 for e in evs if "tool_start" in e and e["tool_start"]["name"] == "generate_image") == 2)
check("loop: results are generated-1.png [image 1] then generated-2.png [image 2]",
      tool_evs[0]["output"].split("\n")[0].startswith("[image ok] generated-1.png · ")
      and "[image 1]" in tool_evs[0]["output"].split("\n")[0]
      and tool_evs[1]["output"].split("\n")[0].startswith("[image ok] generated-2.png · ")
      and "[image 2]" in tool_evs[1]["output"].split("\n")[0],
      tool_evs[0]["output"].split("\n")[0] + " | " + tool_evs[1]["output"].split("\n")[0])
atts = [a for a in store.get_attachments_for_conversation(cid2) if a["kind"] == "image"]
check("loop: both attachments linked to their tool rows with idx 1 and 2",
      len(atts) == 2 and [a["idx"] for a in atts] == [1, 2]
      and all(a["message_id"] is not None for a in atts), str([(a["filename"], a["idx"], a["message_id"]) for a in atts]))
check("loop: generate_image description sent to the model carries the profile listing",
      "LocalSD" in engine.calls[0]["descs"].get("generate_image", "")
      and "A1111" in engine.calls[0]["descs"].get("generate_image", ""),
      engine.calls[0]["descs"].get("generate_image", "")[-120:])

# image_start / image_done: one pair per generate_image call, ordered
# tool_start -> image_start -> image_done -> tool (the UI spinner contract).
seq = []
for e in evs:
    if "tool_start" in e:
        seq.append("tool_start")
    elif "image_start" in e:
        seq.append("image_start")
    elif "image_done" in e:
        seq.append("image_done")
    elif "tool" in e:
        seq.append("tool")
check("loop: image_start/image_done pairs around each generate_image call",
      seq == ["tool_start", "image_start", "image_done", "tool"] * 2, str(seq))
starts = [e["image_start"] for e in evs if "image_start" in e]
check("loop: image_start carries profile + short prompt preview + size",
      len(starts) == 2 and all(s["profile"] == "LocalSD" for s in starts)
      and starts[0]["prompt"] == "first fox" and starts[1]["prompt"] == "second fox"
      and len(starts[0]["prompt"]) <= 120,
      str(starts))
dones = [e["image_done"] for e in evs if "image_done" in e]
check("loop: image_done carries ok + filename + elapsed",
      len(dones) == 2 and all(d["ok"] is True for d in dones)
      and [d["filename"] for d in dones] == ["generated-1.png", "generated-2.png"]
      and all(isinstance(d["elapsed"], (int, float)) for d in dones), str(dones))
check("loop: ctx.events drained (no leftovers after the round)",
      ctx2.events == [], str(ctx2.events))

# failure path: the stub server 500s -> image_done ok=False, no image_start leak
reset_stub("http500")
conv3 = store.create_conversation(model="stub-model", title="diff-fail", code_mode=False)
ctx3 = make_ctx(conv3["id"])
ctx3.engine = ScriptEngine([
    tool_call("generate_image", {"prompt": "boom", "profile": "LocalSD"}),
    answer("sorry"),
])


async def run_loop_fail():
    out = []
    async for ev in agent_loop.run_tool_loop(ctx3, [{"role": "user", "content": "draw"} ]):
        out.append(ev)
    return out


evs_fail = asyncio.run(run_loop_fail())
fail_done = [e["image_done"] for e in evs_fail if "image_done" in e]
check("loop: failed generation still emits image_done ok=False with the error",
      len(fail_done) == 1 and fail_done[0]["ok"] is False and fail_done[0].get("error"),
      str(fail_done))
fail_tool = [e["tool"] for e in evs_fail if "tool" in e]
check("loop: failed generate_image tool row carries the fallback instruction + the prompt",
      len(fail_tool) == 1 and "[fallback:" in fail_tool[0].get("output", "")
      and '"boom"' in fail_tool[0].get("output", ""), str(fail_tool)[:300])
check("generate_image tool description: tells the model to reply with the prompt on failure",
      "reply with the prompt text" in schema["description"]
      and "do not retry more than once" in schema["description"], schema["description"][:200])
check("loop: failed generation emits image_start before image_done",
      [k for e in evs_fail for k in e if k in ("image_start", "image_done")]
      == ["image_start", "image_done"],
      str([k for e in evs_fail for k in e if k in ("image_start", "image_done")]))
reset_stub()

# /api/chat wire (casual + build)
async def fake_supports_tools(model):
    return True


async def fake_false(model):
    return False


async def fake_ctx_len(model):
    return 0


ollama.model_supports_tools = fake_supports_tools
ollama.model_supports_vision = fake_false
ollama.model_supports_think = fake_false
ollama.model_context_length = fake_ctx_len
main.ollama.model_supports_tools = fake_supports_tools

wire_capture = []


def make_fake_chat(script):
    state = {"n": 0}

    async def fake_stream_chat(model, messages, system_prompt="", temperature=0.7, num_ctx=0,
                               tools=None, think=None, max_tokens=0):
        wire_capture.append({
            "system_prompt": system_prompt,
            "tools": [t["function"]["name"] for t in (tools or [])],
            "descs": {t["function"]["name"]: t["function"].get("description", "") for t in (tools or [])},
        })
        step = script[state["n"]] if state["n"] < len(script) else [{"delta": "fallback"}, {"done": True}]
        state["n"] += 1
        for ev in step:
            yield ev

    return fake_stream_chat


fake = make_fake_chat([
    tool_call("generate_image", {"prompt": "a wire fox", "profile": "LocalSD"}),
    answer("done — here is your fox"),
])
ollama.stream_chat = fake
main.ollama.stream_chat = fake
conv3 = store.create_conversation(model="stub-model", title="diff-wire", code_mode=False)
wire = []
with client.stream("POST", "/api/chat", json={
    "conversation_id": conv3["id"], "content": "draw a fox", "model": "stub-model",
    "tools": True, "code_mode": False, "think": "off",
}) as resp:
    check("wire casual: status 200", resp.status_code == 200)
    for line in resp.iter_lines():
        if line:
            wire.append(json.loads(line))
check("wire casual: generate_image offered + description carries profiles",
      "generate_image" in wire_capture[0]["tools"] and "LocalSD" in wire_capture[0]["descs"].get("generate_image", ""))
check("wire casual: system prompt names generate_image",
      "generate_image" in wire_capture[0]["system_prompt"])
check("wire casual: tool_start + tool events on the wire",
      any(e.get("tool_start", {}).get("name") == "generate_image" for e in wire)
      and any(e.get("tool", {}).get("name") == "generate_image" and e["tool"]["exit"] == 0 for e in wire))
check("wire casual: final answer delta intact",
      [e["delta"] for e in wire if "delta" in e] == ["done — here is your fox"])

# build mode directive
wire_capture.clear()
fake = make_fake_chat([answer("ok")])
ollama.stream_chat = fake
main.ollama.stream_chat = fake
conv4 = store.create_conversation(model="stub-model", title="diff-wire-build", code_mode=True)
with client.stream("POST", "/api/chat", json={
    "conversation_id": conv4["id"], "content": "hi", "model": "stub-model",
    "tools": True, "code_mode": True, "think": "off",
}) as resp:
    for _ in resp.iter_lines():
        pass
check("wire build: directive carries the generate_image note + profile listing",
      "generate_image" in wire_capture[0]["system_prompt"]
      and "Diffusion profiles are configured" in wire_capture[0]["system_prompt"]
      and "LocalSD" in wire_capture[0]["system_prompt"],
      wire_capture[0]["system_prompt"][-200:])

# disabled -> not offered, not named
client.patch("/api/settings", json={"disabled_tools": ["generate_image"]})
wire_capture.clear()
fake = make_fake_chat([answer("ok")])
ollama.stream_chat = fake
main.ollama.stream_chat = fake
conv5 = store.create_conversation(model="stub-model", title="diff-wire-off", code_mode=False)
with client.stream("POST", "/api/chat", json={
    "conversation_id": conv5["id"], "content": "hi", "model": "stub-model",
    "tools": True, "code_mode": False, "think": "off",
}) as resp:
    for _ in resp.iter_lines():
        pass
check("wire disabled: generate_image not offered and not named in the prompt",
      "generate_image" not in wire_capture[0]["tools"]
      and "generate_image" not in wire_capture[0]["system_prompt"],
      str(wire_capture[0]["tools"]))
client.patch("/api/settings", json={"disabled_tools": []})

# ---- 7. probe endpoint (POST /api/diffusion/test) -------------------------
reset_stub()
resp = client.post("/api/diffusion/test", json={"kind": "openai_images", "base_url": BASE, "model": "sdxl-test", "api_key": "sk-test"})
r = resp.json()
check("probe openai_images: ok against stub /models",
      resp.status_code == 200 and r.get("ok") is True and r.get("status") == 200, str(r))
check("probe openai_images: detail names GET /models + the model found",
      "GET /models" in r.get("detail", "") and "sdxl-test found" in r.get("detail", ""), r.get("detail"))
auth = (STUB["gets"][-1]["headers"].get("Authorization") or STUB["gets"][-1]["headers"].get("authorization")) if STUB["gets"] else None
check("probe openai_images: sent Authorization header, hit /v1/models",
      auth == "Bearer sk-test" and STUB["gets"] and STUB["gets"][-1]["path"] == "/v1/models",
      str(STUB["gets"][-1] if STUB["gets"] else None))
check("probe openai_images: never POSTs (no generation)", STUB["requests"] == [])
resp = client.post("/api/diffusion/test", json={"kind": "openai_images", "base_url": BASE, "model": "nope"})
r = resp.json()
check("probe openai_images: unknown model still ok, detail says not listed",
      r.get("ok") is True and "nope not listed" in r.get("detail", ""), r.get("detail"))
STUB["get_mode"] = "404models"
STUB["gets"].clear()
resp = client.post("/api/diffusion/test", json={"kind": "openai_images", "base_url": BASE})
r = resp.json()
check("probe openai_images: /models 404 falls back to GET root",
      r.get("ok") is True and "GET / → 200" in r.get("detail", "")
      and [g["path"] for g in STUB["gets"]] == ["/v1/models", "/v1"], f"{r} {STUB['gets']}")
STUB["get_mode"] = "500"
resp = client.post("/api/diffusion/test", json={"kind": "openai_images", "base_url": BASE})
r = resp.json()
check("probe openai_images: HTTP 500 -> ok False with status + body",
      r.get("ok") is False and r.get("status") == 500 and "HTTP 500" in r.get("detail", "") and "boom" in r.get("detail", ""), str(r))
STUB["get_mode"] = "badjson"
resp = client.post("/api/diffusion/test", json={"kind": "openai_images", "base_url": BASE})
r = resp.json()
check("probe openai_images: 200 non-JSON -> ok True, plain detail",
      r.get("ok") is True and "GET /models → 200" in r.get("detail", ""), str(r))
reset_stub()
resp = client.post("/api/diffusion/test", json={"kind": "openai_images", "base_url": f"http://127.0.0.1:{DEAD_PORT}/v1"})
r = resp.json()
check("probe unreachable server -> ok False, detail says could not reach",
      resp.status_code == 200 and r.get("ok") is False and r.get("status") == 0 and "could not reach" in r.get("detail", ""), str(r))
resp = client.post("/api/diffusion/test", json={"kind": "a1111", "base_url": f"http://127.0.0.1:{PORT}"})
r = resp.json()
check("probe a1111: ok against /sdapi/v1/sd-models, honest Phase 1 note",
      r.get("ok") is True and "sd-models" in r.get("detail", "") and "1 checkpoint" in r.get("detail", "")
      and "Phase 1" in r.get("detail", ""), str(r))
resp = client.post("/api/diffusion/test", json={"kind": "comfy", "base_url": f"http://127.0.0.1:{PORT}"})
r = resp.json()
check("probe comfy: ok against /system_stats, version + honest Phase 2 note",
      r.get("ok") is True and "ComfyUI 0.3.0" in r.get("detail", "") and "Phase 2" in r.get("detail", ""), str(r))
resp = client.post("/api/diffusion/test", json={"kind": "openai_images", "base_url": "ftp://127.0.0.1:1/v1"})
check("probe bad url (non-http) -> 422", resp.status_code == 422 and "http(s)" in resp.text, resp.text[:160])
resp = client.post("/api/diffusion/test", json={"kind": "openai_images", "base_url": ""})
check("probe empty base_url -> 422", resp.status_code == 422, resp.text[:160])
resp = client.post("/api/diffusion/test", json={"kind": "midjourney", "base_url": BASE})
check("probe unknown kind -> 422", resp.status_code == 422 and "kind must be one of" in resp.text, resp.text[:160])

# ---- 8. frontend source checks --------------------------------------------
ROOT = Path(__file__).resolve().parents[2]
chat = (ROOT / "frontend" / "src" / "components" / "ChatView.jsx").read_text(encoding="utf-8")
check("ChatView.jsx: ImageBlock + [image ok] dispatch + img override",
      "function ImageBlock(" in chat and "startsWith('[image ok]')" in chat
      and "img({ src, alt, node: _node, ...props })" in chat and "/api/attachments/" in chat)
check("ChatView.jsx: ImageBlock has [ open ] / [ download ] actions",
      "[ open ]" in chat and "[ download ]" in chat and "downloadImage(" in chat)
settings_src = (ROOT / "frontend" / "src" / "components" / "SettingsModal.jsx").read_text(encoding="utf-8")
check("SettingsModal.jsx: diffusion profiles section + draft filter",
      "function validDiffProfiles(list)" in settings_src
      and "[ + add diffusion profile ]" in settings_src
      and "Diffusion profiles — generate_image" in settings_src
      and 'value="openai_images"' in settings_src and 'value="a1111"' in settings_src and 'value="comfy"' in settings_src)
src_sites = len(re.findall(r"diffusionProfiles: validDiffProfiles\(", settings_src))
src_commit = len(re.findall(r"commitNow\(\{ diffusionProfiles: validDiffProfiles\(", settings_src))
check("SettingsModal.jsx: all 4 diffusionProfiles commits go through validDiffProfiles",
      src_sites == 4 and src_commit == 3, f"{src_sites} sites / {src_commit} commitNow")
app_src = (ROOT / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")
check("App.jsx: diffusion_profiles payload + state + prop",
      "diffusion_profiles: diffusionProfiles" in app_src and "setDiffusion(" in app_src
      and "diffusionProfiles={diffusion.profiles}" in app_src)
api_src = (ROOT / "frontend" / "src" / "api.js").read_text(encoding="utf-8")
check("api.js: dispatches onImageStart / onImageDone",
      "if (obj.image_start) handlers.onImageStart?.(obj.image_start)" in api_src
      and "if (obj.image_done) handlers.onImageDone?.(obj.image_done)" in api_src)
check("App.jsx: onImageStart pushes a spinner line, onImageDone replaces it",
      "onImageStart: (e) =>" in app_src and "onImageDone: (e) =>" in app_src
      and "// generating image" in app_src and "// image ready: " in app_src
      and "// image failed: " in app_src and "spinner: true" in app_src
      and "pendingImageRef" in app_src)
check("ChatView.jsx: system line renders the spinner class when m.spinner",
      'className="image-spinner"' in chat and "m.spinner" in chat)
css_src = (ROOT / "frontend" / "src" / "index.css").read_text(encoding="utf-8")
check("index.css: .image-spinner + image-spin keyframes",
      ".image-spinner {" in css_src and "@keyframes image-spin" in css_src)
intro_src = (ROOT / "frontend" / "src" / "components" / "EngineIntro.jsx").read_text(encoding="utf-8")
check("EngineIntro.jsx: [ test ] button on the diffusion card form -> /api/diffusion/test",
      "async function testDiffusion()" in intro_src and "'/api/diffusion/test'" in intro_src
      and "'[ test ]'" in intro_src and "// reachable: " in intro_src and "// unreachable: " in intro_src
      and "diffBusy === 'test'" in intro_src)

dist_files = sorted((ROOT / "frontend" / "dist" / "assets").glob("index-*.js"))
if dist_files:
    bundle = dist_files[-1].read_text(encoding="utf-8")
    check("built bundle: contains the diffusion profile UI + ImageBlock strings",
          "add diffusion profile" in bundle and "[image ok]" in bundle and "diffusion_profiles" in bundle,
          dist_files[-1].name)
    check("built bundle: contains the diffusion probe call + reachable/unreachable labels",
          "/api/diffusion/test" in bundle and "reachable: " in bundle and "unreachable: " in bundle,
          dist_files[-1].name)
else:
    print("SKIP  built bundle check (frontend/dist not built)")

print("\n" + ("ALL CHECKS PASSED" if not fails else f"FAILURES: {fails}"))
srv.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if fails else 0)
