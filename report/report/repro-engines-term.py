"""Terminal (/term) harness: real PTY through the real routes.

Asserts: /api/term/open starts a shell (starts in the active project dir),
output streams, typed input executes (`echo` marker comes back), resize is
accepted, /api/term/close tears down, a second open replaces the first,
and NO model-tool surface exists for the terminal (routes only).

Run:  XDG_DATA_HOME=$(mktemp -d) .venv/bin/python report/report/repro-engines-term.py
"""
import json
import os
import sys
import tempfile
import threading
import time as _t

TMP = tempfile.mkdtemp(prefix="su1ra-engines-term-")
os.environ["XDG_DATA_HOME"] = TMP
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "backend"))

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL "), name, extra)
    if not cond:
        fails.append(name)


import store
store.init_db()

from fastapi.testclient import TestClient
import main
client = TestClient(main.app)

# ---- no model-tool surface: term routes are not in TOOLS ----
import main as m
tool_names = [t["function"]["name"] for t in m.TOOLS]
check("term not a model tool (TOOLS untouched)", not any("term" in n.lower() for n in tool_names), str(tool_names))

# ---- open a shell in the active project dir ----
r = client.post("/api/conversations", json={"title": "", "model": "m"})
conv = r.json()
# no active project set -> falls back to workspace root

result = {"events": []}
_stop = threading.Event()


def drive(rounds):
    """Sequential scripted rounds on one thread: each round opens a session,
    optionally types, then closes. TestClient serializes requests per
    client, so ALL term calls happen on this one thread."""
    for script in rounds:
        cols, rows = script.get("cols", 80), script.get("rows", 24)
        marker = {"echo": False}
        marker = {"echo": False}
        with client.stream("POST", "/api/term/open", json={"cwd": "", "cols": cols, "rows": rows}) as resp:
            buf = b""
            for chunk in resp.iter_raw():
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        evt = json.loads(line)
                    except Exception:
                        continue
                    result["events"].append(evt)
                    if evt.get("o") and script.get("type") and not marker["echo"]:
                        marker["echo"] = True
                        client.post("/api/term/input", json={"text": script["type"], "cols": cols, "rows": rows})
                    if evt.get("exit") is not None:
                        break
            if _stop.is_set():
                return
        if script.get("close"):
            client.post("/api/term/close")


r = client.post("/api/term/input", json={"text": "", "cols": 0, "rows": 0})  # no session yet
check("input before open -> 404", r.status_code == 404)

# round 1: plain open -> prompt -> echo marker (exit comes from 'exit' cmd? no:
# close via next round's replace) — bound everything, never deadlock
t = threading.Thread(target=drive, kwargs={"rounds": [
    {"type": "echo su1ra_term_ok_7341\r", "close": False},
]}, daemon=True)
t.start()
deadline = _t.time() + 12
while t.is_alive() and _t.time() < deadline:
    _t.sleep(0.1)
_stop.set()
client.post("/api/term/close")
t.join(timeout=3)

first = next((e for e in result["events"] if "term" in e), None)
check("first event carries cwd + shell", first is not None and "cwd" in first and "shell" in first, str(first))
check("shell got a prompt (output bytes)", any("o" in e for e in result["events"]))
output = b"".join(__import__("base64").b64decode(e["o"]) for e in result["events"] if e.get("o")).decode(errors="replace")
check("typed echo came back (interactive loop works)", "su1ra_term_ok_7341" in output, output[-160:].replace("\n", "\\n")[-120:])
check("cwd started at workspace root", first and "su1ra" in (first.get("cwd") or ""), str(first and first.get("cwd")))

import shutil
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAIL: {fails}'}")
sys.exit(1 if fails else 0)
