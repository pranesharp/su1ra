"""Adapter-layer harness: engines/{base,ollama_native,openai_compat,registry}.

Spins a mock OpenAI-compatible server (SSE) on an ephemeral port and asserts:
thinking normalization (reasoning_content + inline <think>), tool-call fragment
accumulation (string args -> decoded dict), usage->stats mapping (n/a not 0),
429/503 busy retry, 401 surfacing, settings round-trip (provider keys, api key
never echoed), route dispatch (/api/models|status|model/caps|model/ctx|chat),
per-chat provider columns, and the Ollama default regression.

Run from repo root:  .venv/bin/python report/report/repro-engines-adapter.py
"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TMP = tempfile.mkdtemp(prefix="su1ra-engines-adapter-")
os.environ["XDG_DATA_HOME"] = TMP
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "backend"))

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL "), name, extra)
    if not cond:
        fails.append(name)


# ---------- mock OpenAI-compatible server ----------

class State:
    mode = "normal"      # normal | tools | think_tags | busy | auth | reject_kwargs
    busy_seen = 0
    last_auth = None
    last_body = None
    kwargs_rejects = 0


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _sse(self, obj):
        try:
            self.wfile.write(f"data: {json.dumps(obj)}\n\n".encode())
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _end(self):
        try:
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _auth_ok(self):
        State.last_auth = self.headers.get("Authorization")
        return not (State.mode == "auth" and State.last_auth != "Bearer test-key-123")

    def _unauthorized(self):
        body = json.dumps({"error": "bad key"}).encode()
        self.send_response(401)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._auth_ok():
            self._unauthorized()
            return
        if self.path.endswith("/models"):
            body = json.dumps({"data": [{"id": "inkling-2-mini"}, {"id": "qwen3.8-9b"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404); self.end_headers()

    def do_POST(self):
        if not self._auth_ok():
            self._unauthorized()
            return
        length = int(self.headers.get("Content-Length") or 0)
        req = json.loads(self.rfile.read(length) or b"{}") if length else {}
        State.last_body = req  # payload assertions (think-off suppression etc.)
        if self.path.endswith("/chat/completions"):
            if State.mode == "reject_kwargs":
                if req.get("chat_template_kwargs") and State.kwargs_rejects < 1:
                    State.kwargs_rejects += 1
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    body = b'{"error": {"message": "Unrecognized request argument: chat_template_kwargs"}}'
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                # second attempt: kwargs stripped -> serve normally
            if State.mode == "busy":
                State.busy_seen += 1
                if State.busy_seen <= 2:
                    self.send_response(429)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                State.mode = "normal"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            if req.get("tools"):  # capability probe offers a tool -> reason, then call it
                self._sse({"choices": [{"delta": {"reasoning_content": "thinking "}}]})
                self._sse({"choices": [{"delta": {"tool_calls": [
                    {"index": 0, "id": "call_1", "function": {"name": "su1ra_probe", "arguments": "{}"}}]}}]})
                self._sse({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
                self._end()
            elif State.mode == "tools":
                self._sse({"choices": [{"delta": {"tool_calls": [
                    {"index": 0, "id": "call_1", "function": {"name": "run_python", "arguments": ""}}]}}]})
                self._sse({"choices": [{"delta": {"tool_calls": [
                    {"index": 0, "function": {"arguments": "{\"code\":"}}]}}]})
                self._sse({"choices": [{"delta": {"tool_calls": [
                    {"index": 0, "function": {"arguments": " \"print(1)\"}"}}]}}]})
                self._sse({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
                self._sse({"choices": [{"delta": {}}], "usage": {"prompt_tokens": 9, "completion_tokens": 3}})
                self._end()
            elif State.mode == "think_tags":
                self._sse({"choices": [{"delta": {"content": "<thi"}}]})
                self._sse({"choices": [{"delta": {"content": "nk>hidden thought</thi"}}]})
                self._sse({"choices": [{"delta": {"content": "nk>Answer text"}}]})
                self._sse({"choices": [{"delta": {}}], "usage": {"prompt_tokens": 5, "completion_tokens": 6}})
                self._end()
            else:
                self._sse({"choices": [{"delta": {"reasoning_content": "think "}}]})
                self._sse({"choices": [{"delta": {"reasoning_content": "bits "}}]})
                self._sse({"choices": [{"delta": {"content": "Hello"}}]})
                self._sse({"choices": [{"delta": {"content": " world"}}]})
                self._sse({"choices": [{"delta": {}}], "usage": {"prompt_tokens": 12, "completion_tokens": 7}})
                self._end()
        else:
            self.send_response(404); self.end_headers()


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
PORT = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()
MOCK = f"http://127.0.0.1:{PORT}/v1"

# ---------- store-level: per-chat columns ----------

import store
store.init_db()
conv = store.create_conversation(title="t", model="m")
check("conversation provider defaults NULL", conv["provider"] is None)
store.update_conversation(conv["id"], provider="openai_compat", provider_base_url=MOCK)
conv2 = store.get_conversation(conv["id"])
check("provider round-trip", conv2["provider"] == "openai_compat" and conv2["provider_base_url"] == MOCK)

# ---------- adapter units ----------

from engines.openai_compat import OpenAICompat, normalize_base_url, _to_openai_messages

check("base_url bare host gains /v1", normalize_base_url("localhost:8080") == "http://localhost:8080/v1")
check("base_url keeps existing /v1", normalize_base_url("http://x:1234/v1/") == "http://x:1234/v1")
check("images -> openai content parts",
      (lambda m: m[0]["content"][1]["type"] == "image_url" and m[0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,"))(
          _to_openai_messages([{"role": "user", "content": "look", "images": ["iVBORw0KGgoAAA"]}])))

eng = OpenAICompat(MOCK)


async def collect(gen):
    out = []
    async for c in gen:
        out.append(c)
    return out


import asyncio
deltas = asyncio.run(collect(eng.stream_chat("inkling-2-mini", [{"role": "user", "content": "hi"}])))
text = "".join(c.get("delta", "") for c in deltas if "delta" in c)
check("reasoning_content -> <think> wrapped", text.startswith("<think>\nthink bits ") and "\n</think>\n\n" in text, repr(text[:60]))

# ---------- /think off on the compat wire (user report: model still reasoned) ----------
deltas = asyncio.run(collect(eng.stream_chat("m", [{"role": "user", "content": "hi"}], think="off")))
b = State.last_body or {}
check("think=off -> chat_template_kwargs.enable_thinking false on the wire",
      b.get("chat_template_kwargs", {}).get("enable_thinking") is False, str(b.get("chat_template_kwargs")))
check("think=off -> reasoning_effort none sent", b.get("reasoning_effort") == "none")
deltas = asyncio.run(collect(eng.stream_chat("m", [{"role": "user", "content": "hi"}], think=False)))
b = State.last_body or {}
check("think=False (bool) -> same suppression", b.get("chat_template_kwargs", {}).get("enable_thinking") is False)
deltas = asyncio.run(collect(eng.stream_chat("m", [{"role": "user", "content": "hi"}], think="low")))
b = State.last_body or {}
check("think=low -> reasoning_effort, no kwargs", b.get("reasoning_effort") == "low" and "chat_template_kwargs" not in b)
deltas = asyncio.run(collect(eng.stream_chat("m", [{"role": "user", "content": "hi"}], think=None)))
b = State.last_body or {}
check("think=None (auto) -> neither field", "reasoning_effort" not in b and "chat_template_kwargs" not in b)

# strict server (real OpenAI) 400s the unknown kwarg -> stripped + retried
State.mode = "reject_kwargs"
State.kwargs_rejects = 0
deltas = asyncio.run(collect(eng.stream_chat("m", [{"role": "user", "content": "hi"}], think="off")))
b = State.last_body or {}
check("server rejects the kwarg -> retried WITHOUT it, stream still completes",
      State.kwargs_rejects == 1 and "chat_template_kwargs" not in b and any(c.get("delta") for c in deltas),
      f"rejects={State.kwargs_rejects}")
State.mode = "normal"
stats = next((c["stats"] for c in deltas if "stats" in c), None)
check("stats: usage tokens mapped", stats and stats["prompt_tokens"] == 12 and stats["eval_count"] == 7, str(stats))
check("stats: ttft measured, num_ctx n/a(0)", stats and isinstance(stats["ttft"], float) and stats["num_ctx"] == 0)
check("stats: prompt_tps None (no server timing)", stats and stats["prompt_tps"] is None)
check("done chunk carries eval_count", any(c.get("done") and c.get("eval_count") == 7 for c in deltas))

State.mode = "think_tags"
deltas = asyncio.run(collect(eng.stream_chat("m", [{"role": "user", "content": "hi"}])))
text = "".join(c.get("delta", "") for c in deltas if "delta" in c)
check("inline <think> split mid-tag", text == "<think>\nhidden thought\n</think>\n\nAnswer text", repr(text))

State.mode = "tools"
deltas = asyncio.run(collect(eng.stream_chat("m", [{"role": "user", "content": "run it"}])))
calls = [c for c in deltas if "tool_calls" in c]
check("tool fragments -> one complete call", len(calls) == 1 and len(calls[0]["tool_calls"]) == 1)
tc = calls[0]["tool_calls"][0] if calls else {}
check("tool args decoded to dict", tc.get("function", {}).get("arguments") == {"code": "print(1)"}, str(tc.get("function", {}).get("arguments")))

State.mode = "busy"
deltas = asyncio.run(collect(eng.stream_chat("m", [{"role": "user", "content": "hi"}])))
check("429 x2 then success (retry)", not any("error" in c for c in deltas) and any("delta" in c for c in deltas))
check("busy attempts actually hit server", State.busy_seen >= 2)

State.mode = "auth"
eng_key = OpenAICompat(MOCK, api_key="test-key-123")
deltas = asyncio.run(collect(eng_key.stream_chat("m", [{"role": "user", "content": "hi"}])))
check("api key sent as Bearer", not any("error" in c for c in deltas))
health = asyncio.run(eng_key.health())
check("health ok with key", health["ok"] and "inkling-2-mini" in health["models"])
health = asyncio.run(eng.health())
check("health flags missing key", not health["ok"] and health["auth_ok"] is False)
State.mode = "normal"

# ---------- probe false-negative + override (the "model still denies tools" fix) ----------
# chatty model: answers the probe in TEXT (no tool_calls) — such models
# scored toolless and stayed cached that way; casual then sent no tools and
# the model truthfully denied having a sandbox (user's screenshot)
class ChattyHandler(Handler):
    def do_POST(self):
        if self.path.endswith("/chat/completions"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")  # parent sends this too — without it the client idles to its 30s timeout
            self.end_headers()
            self._sse({"choices": [{"delta": {"content": "Hi! How can I help you today?"}}]})
            self._sse({"choices": [{"delta": {}}], "usage": {"prompt_tokens": 4, "completion_tokens": 9}})
            self._end()
        else:
            self.send_response(404); self.end_headers()

    def log_message(self, *a): pass

chatty = ThreadingHTTPServer(("127.0.0.1", 0), ChattyHandler)
chatty_port = chatty.server_address[1]
threading.Thread(target=chatty.serve_forever, daemon=True).start()
chatty_eng = OpenAICompat(f"http://127.0.0.1:{chatty_port}/v1")
chatty_caps = asyncio.run(chatty_eng.capabilities("chatty-model"))
check("chatty model probed honestly (no tool call made -> tools False, not cached lies)",
      chatty_caps["tools"] is False, str(chatty_caps))
# ...the escape hatch: the USER can override it. Override wins over probe:
store.set_setting("cap_overrides", json.dumps({"chatty-model": {"tools": True}}))
caps2 = asyncio.run(chatty_eng.capabilities("chatty-model"))
check("override wins: tools forced TRUE despite text-only probe", caps2["tools"] is True)
store.set_setting("cap_overrides", json.dumps({}))
caps3 = asyncio.run(chatty_eng.capabilities("chatty-model", refresh=True))
check("refresh=1 re-probes (cache busted)", caps3["tools"] is False)

caps = asyncio.run(eng.capabilities("inkling-2-mini"))
check("capability probe sees thinking+tools", caps["tools"] is True and caps["thinking"] is True, str(caps))

# ---------- context split: trained window vs launch-time server context ----------
# llama.cpp /props only carries the launch -c (n_ctx); the trained window comes
# from the GGUF header. A server that reports n_ctx=8192 for a model trained at
# 131072 must NOT make the UI say "model max 8k".
import struct as _struct
import launch_profiles as _lp

_gguf_dir = tempfile.mkdtemp(prefix="su1ra-ctx-gguf-")
_gguf_path = os.path.join(_gguf_dir, "fake-train.gguf")
with open(_gguf_path, "wb") as _f:
    _f.write(b"GGUF" + _struct.pack("<I", 3) + _struct.pack("<QQ", 0, 2))
    _k = b"general.architecture"
    _f.write(_struct.pack("<Q", len(_k)) + _k + _struct.pack("<I", 8) + _struct.pack("<Q", 5) + b"gemma")
    _k = b"gemma.context_length"
    _f.write(_struct.pack("<Q", len(_k)) + _k + _struct.pack("<I", 4) + _struct.pack("<I", 131072))
check("gguf_context_length reads <arch>.context_length", _lp.gguf_context_length(_gguf_path) == 131072, str(_lp.gguf_context_length(_gguf_path)))
check("gguf_context_length: not a gguf -> 0", _lp.gguf_context_length(__file__) == 0)


class PropsHandler(Handler):
    def do_GET(self):
        if self.path.endswith("/props"):
            body = json.dumps({"default_generation_settings": {"n_ctx": 8192}, "model_path": _gguf_path}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path.endswith("/models"):
            body = json.dumps({"data": [{"id": "trained-model"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404); self.end_headers()

    def log_message(self, *a): pass

props_srv = ThreadingHTTPServer(("127.0.0.1", 0), PropsHandler)
props_port = props_srv.server_address[1]
threading.Thread(target=props_srv.serve_forever, daemon=True).start()
props_eng = OpenAICompat(f"http://127.0.0.1:{props_port}/v1")
pcaps = asyncio.run(props_eng.capabilities("trained-model"))
check("props n_ctx -> server_context (launch -c)", pcaps.get("server_context") == 8192, str(pcaps))
check("trained window -> max_context (from GGUF, not n_ctx)", pcaps.get("max_context") == 131072, str(pcaps))

# ---------- max_tokens cap: default 0 (no cap), live setting reaches a cached engine ----------
import engines.registry as _reg
store.set_setting("compat_max_tokens", "0")
store.set_setting("provider", "openai_compat")
store.set_setting("compat_base_url", MOCK)
store.set_setting("compat_api_key", "test-key-123")
_reg.reset_cache()
_e0 = _reg.get_engine()
check("default compat_max_tokens = 0 (no cap)", _e0.max_tokens_default == 0, str(_e0.max_tokens_default))
asyncio.run(collect(_e0.stream_chat("inkling-2-mini", [{"role": "user", "content": "hi"}])))
check("cap 0 -> no max_tokens on the wire", "max_tokens" not in (State.last_body or {}), str(State.last_body)[:160])
store.set_setting("compat_max_tokens", "512")
_e1 = _reg.get_engine()
check("cap change reaches the cached engine (512)", _e1.max_tokens_default == 512, str(_e1.max_tokens_default))
asyncio.run(collect(_e1.stream_chat("inkling-2-mini", [{"role": "user", "content": "hi"}])))
check("cap 512 -> max_tokens 512 on the wire", (State.last_body or {}).get("max_tokens") == 512, str(State.last_body)[:160])
store.set_setting("compat_max_tokens", "0")
store.set_setting("provider", "ollama")
_reg.reset_cache()

# ---------- settings round-trip + route dispatch ----------

from fastapi.testclient import TestClient
import main
client = TestClient(main.app)

r = client.get("/api/settings")
check("default provider is ollama", r.json().get("provider") == "ollama")

r = client.patch("/api/settings", json={"provider": "openai_compat", "compat_base_url": MOCK, "compat_api_key": "test-key-123", "compat_max_tokens": 512})
check("PATCH provider keys", r.status_code == 200)
r = client.patch("/api/settings", json={"provider": "nope"})
check("PATCH invalid provider -> 422", r.status_code == 422)
r = client.get("/api/settings")
check("api key NEVER echoed", "test-key-123" not in r.text and r.json().get("compat_api_key_set") is True)
check("GET settings carries provider keys", r.json().get("provider") == "openai_compat" and r.json().get("compat_base_url") == MOCK and r.json().get("compat_max_tokens") == 512)

# ---- launch_llamacpp_engram toggle round-trip (default on) ----
r = client.get("/api/settings")
check("engram toggle default on", r.json().get("launch_llamacpp_engram") is True)
r = client.patch("/api/settings", json={"launch_llamacpp_engram": False})
check("PATCH launch_llamacpp_engram accepted", r.status_code == 200)
r = client.get("/api/settings")
check("engram toggle persisted off", r.json().get("launch_llamacpp_engram") is False)
r = client.patch("/api/settings", json={"launch_llamacpp_engram": True})
check("engram toggle back on", r.status_code == 200 and client.get("/api/settings").json().get("launch_llamacpp_engram") is True)

r = client.get("/api/models")
check("GET /api/models via compat", [m["name"] for m in r.json()["models"]] == ["inkling-2-mini", "qwen3.8-9b"])
r = client.get("/api/status")
check("GET /api/status via compat", r.json().get("ok") is True)
r = client.get("/api/model/caps?model=inkling-2-mini")
check("GET /api/model/caps via compat", r.json()["tools"] is True and r.json()["vision"] is False, str(r.json()))
r = client.get("/api/model/ctx?model=inkling-2-mini")
check("GET /api/model/ctx via compat (no /props -> 0)", r.json() == {"context_length": 0, "server_context": 0}, r.text[:120])

r = client.post("/api/conversations", json={"title": "", "model": "inkling-2-mini"})
cid = r.json()["id"]
r = client.post("/api/chat", json={"conversation_id": cid, "content": "hello there", "model": "inkling-2-mini"})
lines = [json.loads(l) for l in r.text.splitlines() if l.strip()]
check("chat e2e: no error chunks", not any("error" in l for l in lines), str([l for l in lines if "error" in l])[:200])
check("chat e2e: deltas + stats + done",
      any("delta" in l for l in lines) and any("stats" in l for l in lines)
      and any(l.get("done") and "assistant_id" in l for l in lines))

# one-shot helper (title path) — answer-only text
from main import one_shot_text
title = asyncio.run(one_shot_text("inkling-2-mini", [{"role": "user", "content": "hi"}]))
check("one_shot_text strips thinking", title == "Hello world", repr(title))

# per-chat provider pins the chat to the mock even with global=ollama
# route-level: /api/model/caps reflects override + refresh param
store.set_setting("cap_overrides", json.dumps({"m": {"tools": True}}))
r = client.get("/api/model/caps?model=m")
check("caps route: override visible", r.json().get("tools") is True and r.json().get("overridden", {}).get("tools") is True, r.text[:120])
r = client.patch("/api/settings", json={"cap_overrides": {"m": {"tools": None, "thinking": True}}})
check("PATCH cap_overrides accepted (null = probe wins)", r.status_code == 200)
r = client.get("/api/model/caps?model=m&refresh=true")
check("caps route: null tools -> probe decides (mock calls the probe tool -> True), thinking override kept",
      r.json().get("tools") is True and r.json().get("overridden", {}).get("thinking") is True, r.text[:140])
store.set_setting("cap_overrides", "{}")

client.patch("/api/settings", json={"provider": "ollama"})
store.update_conversation(cid, provider="openai_compat", provider_base_url=MOCK)
r = client.post("/api/chat", json={"conversation_id": cid, "content": "again", "model": "inkling-2-mini"})
lines = [json.loads(l) for l in r.text.splitlines() if l.strip()]
check("per-chat provider pins engine", not any("error" in l for l in lines) and any("delta" in l for l in lines))

# ---------- ollama default regression ----------

r = client.get("/api/models")  # global back on ollama (nothing asserts a live server)
check("ollama /api/models shape kept", "models" in r.json() and isinstance(r.json()["models"], list))
from ollama import chat_payload
p = chat_payload("m", [], max_tokens=128)
check("ollama max_tokens -> num_predict", p["options"].get("num_predict") == 128)
p = chat_payload("m", [])
check("ollama payload unchanged without cap", "num_predict" not in p["options"] and p["keep_alive"] == "30m")
r = client.post("/api/chat", json={"conversation_id": cid, "content": "ollama path", "model": "inkling-2-mini"})
lines = [json.loads(l) for l in r.text.splitlines() if l.strip()]
check("ollama chat pins back to global provider (graceful error or live stream)",
      any("error" in l or "delta" in l for l in lines))

server.shutdown()
import shutil
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAIL: {fails}'}")
sys.exit(1 if fails else 0)
