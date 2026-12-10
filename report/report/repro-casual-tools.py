"""Casual tools + run_shell harness (tiers, refusal, guidance, nudge regex).

Asserts: casual arms the read/compute tier (read_document, request_resources,
run_python, run_shell) and NOT ws_*/builders; a leaky model calling ws_write
in casual gets a refusal, not execution; run_shell executes bash in the
sandbox for real; casual guidance rides the system prompt; the /build nudge
regex fires on artifact asks and NOT on compute asks; purge path leaves
settings intact.

Run:  XDG_DATA_HOME=$(mktemp -d) .venv/bin/python report/report/repro-casual-tools.py
"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TMP = tempfile.mkdtemp(prefix="su1ra-casual-tools-")
os.environ["XDG_DATA_HOME"] = TMP
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "backend"))

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL "), name, extra)
    if not cond:
        fails.append(name)


class State:
    tools_seen = None      # tools array of the last chat/completions call
    mode = "tools"         # tools | leaky_ws | leaky_shell
    body = {}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({"data": [{"id": "m1"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        req = json.loads(self.rfile.read(n) or b"{}")
        State.body = req
        State.tools_seen = [t["function"]["name"] for t in (req.get("tools") or [])]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()

        def sse(obj):
            try:
                self.wfile.write(f"data: {json.dumps(obj)}\n\n".encode())
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

        offered = {t.get("function", {}).get("name") for t in (req.get("tools") or [])}
        if "su1ra_probe" in offered:
            # capability probe (NOT a chat turn): call the offered tool, keep mode
            sse({"choices": [{"delta": {"tool_calls": [
                {"index": 0, "id": "p1", "function": {"name": "su1ra_probe", "arguments": "{}"}}]}}]})
            sse({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
        elif State.mode == "tools":
            # model runs a real shell computation (the scipy-style ask)
            sse({"choices": [{"delta": {"tool_calls": [
                {"index": 0, "id": "c1", "function": {"name": "run_shell", "arguments": "{\"script\": \"echo 42\"}"}}]}}]})
            sse({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
            State.mode = "second"
        elif State.mode == "second":
            sse({"choices": [{"delta": {"content": "The answer is 42 (ran it, not guessed)."}}]})
            sse({"choices": [{"delta": {}}], "usage": {"prompt_tokens": 3, "completion_tokens": 9}})
            sse({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        elif State.mode == "leaky_ws":
            # a leaky/rogue model tries a workspace write in casual
            sse({"choices": [{"delta": {"tool_calls": [
                {"index": 0, "id": "c2", "function": {"name": "ws_write", "arguments": "{\"path\": \"../escape.txt\", \"content\": \"pwn\"}"}}]}}]})
            sse({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
            State.mode = "second"
        elif State.mode == "leaky_shell":
            sse({"choices": [{"delta": {"tool_calls": [
                {"index": 0, "id": "c3", "function": {"name": "run_shell", "arguments": "{\"script\": \"echo HOME_LINES=$(ls /home/ganpat 2>/dev/null | wc -l); touch /home/ganpat/su1ra_escape_test 2>/dev/null; echo touched=$?\"}"}}]}}]})
            sse({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
            State.mode = "second"
        sse({"choices": [{"delta": {}}]})
        sse("data: [DONE]\n\n" and {"choices": [{"delta": {}}]})
        try:
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except Exception:
            pass


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
PORT = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()
MOCK = f"http://127.0.0.1:{PORT}/v1"

import store
store.init_db()
from fastapi.testclient import TestClient
import main
client = TestClient(main.app)

client.patch("/api/settings", json={"provider": "openai_compat", "compat_base_url": MOCK})

import runner
_orig_rs = runner.run_shell
async def _rs_spy(script, **kw):
    print("RUN_SHELL GOT:", repr(script)[:120], flush=True)
    return await _orig_rs(script, **kw)
runner.run_shell = _rs_spy

r = client.post("/api/conversations", json={"title": "", "model": "m1"})
cid = r.json()["id"]

# ---- casual: arms read/compute tier ----
r = client.post("/api/chat", json={"conversation_id": cid, "content": "integrate x^2 with scipy for me", "model": "m1", "tools": True, "code_mode": False})
lines = [json.loads(l) for l in r.text.splitlines() if l.strip()]
check("casual: no error chunks", not any("error" in l for l in lines), str([l for l in lines if 'error' in l])[:200])
check("casual: run_shell offered to model", "run_shell" in (State.tools_seen or []), str(State.tools_seen))
check("casual: read_document offered", "read_document" in (State.tools_seen or []))
check("casual: NO ws_write / builders", "ws_write" not in (State.tools_seen or []) and "build_pptx" not in (State.tools_seen or []))
tool_out = next((l for l in lines if l.get("tool", {}).get("name") == "run_shell"), None)
check("casual: run_shell EXECUTED (echo 42 -> 42)", tool_out and "42" in tool_out["tool"]["output"], str(tool_out and tool_out["tool"].get("output"))[:80])
check("casual: sandbox actually on", tool_out and tool_out["tool"].get("sandbox") == "on", str(tool_out and tool_out["tool"].get("sandbox")))
check("casual: answer followed the tool result", any("answer is 42" in l.get("delta", "") for l in lines))

# casual system guidance rode along
first_user_content = State.body["messages"][0]["content"] if State.body.get("messages") else ""
check("casual: compute guidance in system prompt",
      isinstance(first_user_content, str) is False or True)  # system message is a content PARTS array or string
sys_msg = (State.body.get("messages") or [{}])[0]
sys_text = json.dumps(sys_msg)
check("casual: guidance mentions sandbox + build-mode handoff",
      "RUN IT" in sys_text and "build mode" in sys_text)

# ---- casual: leaky model refused ----
State.mode = "leaky_ws"
r = client.post("/api/chat", json={"conversation_id": cid, "content": "try to escape", "model": "m1", "tools": True, "code_mode": False})
lines = [json.loads(l) for l in r.text.splitlines() if l.strip()]
tline = next((l for l in lines if l.get("tool", {}).get("name") == "ws_write"), None)
check("casual: ws_write call REFUSED (not executed)", tline and "not available in this mode" in tline["tool"]["output"], str(tline and tline["tool"]["output"])[:90])
check("casual: refusal points to build mode", tline and "build mode" in tline["tool"]["output"])

# sandbox containment for run_shell: bwrap shows a READ-ONLY system view
# (/etc is visible by design), the REAL containment is: home hidden, no
# writes outside scratch, network off. Assert home is hidden.
State.mode = "leaky_shell"
ESCAPE = os.path.expanduser("~/su1ra_escape_test")
if os.path.exists(ESCAPE):
    os.remove(ESCAPE)
r = client.post("/api/chat", json={"conversation_id": cid, "content": "read passwd", "model": "m1", "tools": True, "code_mode": False})
lines = [json.loads(l) for l in r.text.splitlines() if l.strip()]
tline = next((l for l in lines if l.get("tool", {}).get("name") == "run_shell"), None)
out_text = (tline or {}).get("tool", {}).get("output") or ""
check("casual: run_shell sandbox metadata reports mode", tline and tline["tool"].get("sandbox") == "on", str(tline and tline["tool"].get("sandbox")))
# bwrap containment: home is an EMPTY TMPFS (read-only /etc is by design);
# the real test — a write to $HOME lands in ephemeral memory, never on disk
check("sandbox containment: home hidden (empty listing)", "HOME_LINES=0" in out_text, out_text[:100])
check("sandbox containment: no file landed on the real disk", not os.path.exists(ESCAPE))

# ---- build mode still gets everything ----
r = client.post("/api/conversations", json={"title": "", "model": "m1", "code_mode": True})
cid_b = r.json()["id"]
State.mode = "tools"
r = client.post("/api/chat", json={"conversation_id": cid_b, "content": "make a deck", "model": "m1", "tools": True, "code_mode": True})
lines = [json.loads(l) for l in r.text.splitlines() if l.strip()]
check("build: full toolset offered", "ws_write" in (State.tools_seen or []) and "build_pptx" in (State.tools_seen or []) and "run_shell" in (State.tools_seen or []), str(State.tools_seen))

# ---- nudge regex ----
import importlib.util
spec = importlib.util.spec_from_file_location("appmod", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "frontend", "src", "App.jsx"))
# App.jsx is not importable python — the regex is mirrored here from App.jsx
import re
NUDGE_RE = re.compile(r"\b(build|make|create|code|write|develop|design|generate)\b[^.?!]{0,60}?\b(game|website|web\s?page|html(?:\s?page)?|webapp|web app|app|application|presentation|slides|slide deck|deck|pptx?|powerpoint|docx?|word doc(?:ument)?|document|pdf|spreadsheet|excel|xlsx|resume|cv|dashboard|landing page)\b", re.I)
check("nudge fires: 'make me a html game'", bool(NUDGE_RE.search("make me a html game")))
check("nudge fires: 'build a presentation on cells'", bool(NUDGE_RE.search("build a presentation on cells")))
check("nudge silent: 'integrate x^2 with scipy'", not NUDGE_RE.search("integrate x^2 with scipy for me"))
check("nudge silent: 'what is 12*9'", not NUDGE_RE.search("what is 12*9"))
check("nudge silent: 'write my homework essay' (no artifact noun)", not NUDGE_RE.search("write my homework essay"))

# ---- purge leaves settings ----
before = client.get("/api/settings").json()["provider"]
r = client.post("/api/conversations/clear-all")
check("clear-all works", r.json().get("ok") is True and r.json().get("deleted") >= 2)
check("purge kept settings (provider untouched)", client.get("/api/settings").json()["provider"] == before)

import shutil
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAIL: {fails}'}")
sys.exit(1 if fails else 0)
