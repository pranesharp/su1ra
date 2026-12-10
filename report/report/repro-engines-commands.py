"""Command-dispatch + provider-aware UI harness (task 2).

Asserts: verb_caps on both engines, /api/status carries provider+verb_caps,
not-supported payloads for pull/unload/delete/eject under openai_compat,
/connect = health probe under compat, /api/provider/test (with key override,
key never echoed), /api/disk None under compat, birth-pinning of chats, and
the ollama path keeping its shapes.

Run:  XDG_DATA_HOME=$(mktemp -d) .venv/bin/python report/report/repro-engines-commands.py
"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TMP = tempfile.mkdtemp(prefix="su1ra-engines-cmd-")
os.environ["XDG_DATA_HOME"] = TMP
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "backend"))

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL "), name, extra)
    if not cond:
        fails.append(name)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.endswith("/models"):
            self._json(200, {"data": [{"id": "inkling-2-mini"}]})
        else:
            self._json(404, {"error": "no"})

    def do_POST(self):
        if self.path.endswith("/chat/completions"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b"data: {\"choices\": [{\"delta\": {\"content\": \"hi\"}}]}\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            self._json(404, {"error": "no"})


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
PORT = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()
MOCK = f"http://127.0.0.1:{PORT}/v1"

import store
import launch_profiles
store.init_db()

from engines.base import Engine
from engines.ollama_native import OllamaNative
from engines.openai_compat import OpenAICompat

class _MinimalEngine(Engine):
    async def list_models(self):
        return []

    async def capabilities(self, model_id):
        return {}

    async def health(self):
        return {}

    async def stream_chat(self, *a, **k):
        yield {}


check("base default verb_caps all false", not any(_MinimalEngine(name="x", base_url="").verb_caps().values()))
check("ollama verb_caps all true", all(OllamaNative().verb_caps().values()))
caps = OpenAICompat(MOCK).verb_caps()
check("compat verb_caps: mgmt verbs false, start/stop follow launch profiles",
      caps["pull"] is False and caps["remove"] is False and caps["library"] is False
      and caps["unload"] is False and caps["stop"] is launch_profiles.has_spawned() and isinstance(caps["start"], bool))

from fastapi.testclient import TestClient
import main
client = TestClient(main.app)

# ---- global provider still ollama (fresh tmp DB) ----
r = client.get("/api/status")
check("status carries provider=ollama", r.json().get("provider") == "ollama")
check("status carries verb_caps (pull true)", r.json().get("verb_caps", {}).get("pull") is True)

# ---- switch global to compat ----
r = client.patch("/api/settings", json={"provider": "openai_compat", "compat_base_url": MOCK})
check("PATCH provider", r.status_code == 200)

r = client.get("/api/status")
check("status provider=openai_compat", r.json().get("provider") == "openai_compat")
check("status verb_caps pull=false", r.json().get("verb_caps", {}).get("pull") is False)

# ---- not-supported dispatches under compat ----
r = client.post("/api/models/pull", json={"model": "qwen3.8"})
line = json.loads(r.text.strip().splitlines()[0])
check("pull -> NDJSON error, no equivalent", "no equivalent on openai_compat" in line.get("error", ""))

r = client.post("/api/models/unload", json={"model": "qwen3.8"})
check("unload -> not_supported payload", r.json().get("not_supported") is True and "no equivalent" in r.json().get("error", ""))

r = client.request("DELETE", "/api/models/qwen3.8")
check("DELETE model -> 400 with guidance", r.status_code == 400 and "no equivalent" in r.json().get("detail", ""))

r = client.post("/api/eject")
check("eject -> not_supported (user-managed)", r.json().get("not_supported") is True and "user-managed" in r.json().get("error", ""))

r = client.get("/api/disk")
check("disk -> free None (not fake 0)", r.json().get("free") is None)

# ---- /connect = probe under compat ----
r = client.post("/api/connect")
j = r.json()
check("connect probes health", j.get("ok") is True and j.get("provider") == "openai_compat")
check("connect lists models", "inkling-2-mini" in (j.get("models") or []))

# ---- /api/provider/test ----
r = client.post("/api/provider/test", json={})
check("provider/test via saved settings", r.json().get("ok") is True and r.json().get("provider") == "openai_compat")
r = client.post("/api/provider/test", json={"base_url": "http://127.0.0.1:1/v1"})
check("provider/test override: dead port fails clearly", r.json().get("ok") is False and "Cannot" in (r.json().get("error") or "") or r.json().get("ok") is False)
r = client.post("/api/provider/test", json={"base_url": MOCK, "api_key": "sk-test-123"})
check("provider/test with key override", r.json().get("ok") is True)
check("provider/test never echoes the key", "sk-test-123" not in r.text)

# ---- birth pinning ----
r = client.post("/api/conversations", json={"title": "", "model": "inkling-2-mini"})
j = r.json()
check("new chat pinned to compat", j.get("provider") == "openai_compat" and j.get("provider_base_url") == MOCK)

r = client.post("/api/chat", json={"conversation_id": j["id"], "content": "ping", "model": "inkling-2-mini"})
lines = [json.loads(l) for l in r.text.splitlines() if l.strip()]
check("pinned chat streams via compat", not any("error" in l for l in lines) and any(l.get("delta") == "hi" for l in lines))

# ---- back to ollama: shapes unchanged ----
client.patch("/api/settings", json={"provider": "ollama"})
r = client.get("/api/status")
check("status back to ollama", r.json().get("provider") == "ollama" and r.json().get("verb_caps", {}).get("pull") is True)
r = client.post("/api/models/pull", json={"model": ""})
check("pull empty name still 422", r.status_code == 422)
r = client.get("/api/disk")
check("disk back to real free bytes", isinstance(r.json().get("free"), int))
r = client.post("/api/conversations", json={"title": "", "model": "m"})
check("new chat on ollama stays unpinned (NULL)", r.json().get("provider") is None)

server.shutdown()
import shutil
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAIL: {fails}'}")
sys.exit(1 if fails else 0)
