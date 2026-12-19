"""Context-note instruction + casual clock-note gating harness.

Covers the two fixes for the "model parrots the trailing context note" bug:
  A. CONTEXT_NOTE_RULE is appended to the system prompt in BOTH modes
     (casual has no sysp.txt, so it must ride the casual guidance block).
  D. The OS-clock trailing context note is injected in BUILD mode only —
     casual gets no trailing note (get_datetime is in the everywhere tier).

Run:  XDG_DATA_HOME=$(mktemp -d) APPDATA=$(mktemp -d) .venv/Scripts/python.exe report/report/repro-context-note.py
"""
import os
import sys
import tempfile
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="su1ra-ctxnote-")
os.environ["XDG_DATA_HOME"] = TMP
os.environ["APPDATA"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

import store
store.init_db()

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL "), name, extra)
    if not cond:
        fails.append(name)


from fastapi.testclient import TestClient
import main, ollama

client = TestClient(main.app)
CTX_MARK = "[context note — auto-attached by the system"

calls = []
orig_stream, orig_supports = ollama.stream_chat, ollama.model_supports_tools


async def fake_stream(model, messages, system_prompt="", temperature=0.7, num_ctx=0,
                      tools=None, think=None, max_tokens=None):
    calls.append({"messages": messages, "system_prompt": system_prompt, "tools": tools})
    yield {"delta": "ok"}


async def fake_supports(model):
    return True


ollama.stream_chat = fake_stream
ollama.model_supports_tools = fake_supports


def send(conv_id, text, code_mode):
    calls.clear()
    with client.stream("POST", "/api/chat", json={
        "conversation_id": conv_id, "content": text, "tools": True, "code_mode": code_mode,
    }) as resp:
        body = "".join(resp.iter_text())
    assert '"error"' not in body, body[:300]
    return calls[0] if calls else None


# ---- A: the rule is in the system prompt in both modes ----
casual = client.post("/api/conversations", json={"model": "test-model", "code_mode": False}).json()
build = client.post("/api/conversations", json={"model": "test-model", "code_mode": True}).json()

c = send(casual["id"], "hello", False)
check("A: casual system prompt carries CONTEXT_NOTE_RULE",
      "system-injected metadata" in c["system_prompt"] and "Never mention" in c["system_prompt"])
check("A: casual system prompt still carries the tool guidance",
      "web_search" in c["system_prompt"])

b = send(build["id"], "hello", True)
check("A: build system prompt carries CONTEXT_NOTE_RULE",
      "system-injected metadata" in b["system_prompt"] and "Never mention" in b["system_prompt"])
check("A: build system prompt still carries the directive",
      "FILE-FIRST DELIVERY" in b["system_prompt"])

# ---- D: the clock note is build-only ----
check("D: casual has NO trailing context note",
      not any(CTX_MARK in (m.get("content") or "") for m in c["messages"]),
      repr([m["role"] for m in c["messages"]]))
check("D: casual last message is the user's own text",
      c["messages"][-1]["role"] == "user" and c["messages"][-1]["content"] == "hello")
check("D: build DOES get the trailing clock note",
      any(CTX_MARK in (m.get("content") or "") for m in b["messages"]),
      repr([m["role"] for m in b["messages"]]))
check("D: build clock note is a separate trailing user message",
      b["messages"][-1]["role"] == "user" and CTX_MARK in b["messages"][-1]["content"]
      and b["messages"][-2]["content"] == "hello")

# ---- the rule constant is exported and non-empty ----
check("CONTEXT_NOTE_RULE exists and is non-empty",
      isinstance(main.CONTEXT_NOTE_RULE, str) and len(main.CONTEXT_NOTE_RULE) > 40)

ollama.stream_chat = orig_stream
ollama.model_supports_tools = orig_supports

import shutil
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAIL: {fails}'}")
sys.exit(1 if fails else 0)
