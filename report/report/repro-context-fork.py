"""Repro: context conservation — auto AGENTS.md summary + 99% fork.

Covers:
  1. context_summary: template sections, path resolution (casual
     DATA_DIR/summaries/<id>.md vs build <project>/AGENTS.md, project-less
     build falls back to the casual file), write/read round-trip + cap,
     inject_summary (empty = unchanged, non-empty = addendum), transcript
     thinking strip + tail cap.
  2. save_context: registry row (everywhere, disableable), TOOLS schema,
     EVERYWHERE_TOOLS, armed in casual + build, execute_tool e2e (casual file,
     build project file), empty summary rejected, disabled -> tier-gate
     refusal.
  3. Threshold events on the /api/chat wire: context_warn level warn at 80%,
     level fork at 99%, nothing below, once per level per request, char/4
     fallback when the server reports no usage, capability-probe window when
     the chat has no context_length.
  4. POST /api/conversations/{id}/fork: new row (same code_mode/model/provider
     pin), summary as a system-prompt addendum, no copied messages, old chat
     forked_to, summary file written, stored-summary fallback, no-message fork,
     404, build-mode fork writes the project AGENTS.md.
  5. Settings: context_warn_pct / context_fork_pct defaults, round-trip, 422s
     (out of range, warn >= fork).
  6. Frontend source: api.js onContextWarn + forkConversation, App.jsx banner
     with [ fork ] / [ dismiss ], forkChat, /chats "→ forked" marker.
  7. store: forked_to column migration + update_conversation accepts it.

Run:  XDG_DATA_HOME=$(mktemp -d) APPDATA=$(mktemp -d) .venv/Scripts/python.exe report/report/repro-context-fork.py
"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="su1ra-context-fork-")
os.environ["XDG_DATA_HOME"] = TMP
os.environ["APPDATA"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

import store  # noqa: E402
store.init_db()

import agent_loop  # noqa: E402
import context_summary  # noqa: E402
import main  # noqa: E402
import ollama  # noqa: E402
import tool_registry  # noqa: E402
import workspace  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL "), name, extra)
    if not cond:
        fails.append(name)


client = TestClient(main.app)

# ---- 1. template + path resolution ----
for section in ("## Goal", "## Decisions", "## State", "## Files", "## Next", "## User prefs"):
    check(f"template has {section}", section in context_summary.TEMPLATE)

casual = client.post("/api/conversations", json={"model": "m", "code_mode": False}).json()
build = client.post("/api/conversations", json={"model": "m", "code_mode": True}).json()

casual_path = context_summary.summary_path(casual["id"], False)
check("casual summary path is DATA_DIR/summaries/<id>.md",
      casual_path == store.DATA_DIR / "summaries" / f"{casual['id']}.md", str(casual_path))
check("build summary path without a project falls back to the casual file",
      context_summary.summary_path(build["id"], True) == store.DATA_DIR / "summaries" / f"{build['id']}.md")

workspace.mkdir("fork-proj")
workspace.set_active_project("fork-proj")
proj_path = context_summary.summary_path(build["id"], True)
check("build summary path with an active project is <project>/AGENTS.md",
      proj_path == workspace.project_dir() / "AGENTS.md", str(proj_path))
check("project summary path sits inside the workspace root",
      workspace.root() in proj_path.parents, str(proj_path))

res = context_summary.write_summary(casual["id"], False, "## Goal\n- test\n")
check("write_summary reports ok + path + chars",
      res.get("ok") and res["chars"] == len("## Goal\n- test") and Path(res["path"]).is_file(), str(res))
check("read_summary round-trips", context_summary.read_summary(casual["id"], False).strip() == "## Goal\n- test")
check("read_summary of a missing file is empty",
      context_summary.read_summary(999999, False) == "")
big = context_summary.write_summary(casual["id"], False, "x" * (context_summary.MAX_SUMMARY_CHARS + 500))
check("write_summary caps the text", big["chars"] == context_summary.MAX_SUMMARY_CHARS, str(big["chars"]))

check("inject_summary with no text leaves the prompt alone",
      context_summary.inject_summary("SYS", "") == "SYS"
      and context_summary.inject_summary("", "") == "")
injected = context_summary.inject_summary("SYS", "## Goal\n- x")
check("inject_summary appends the addendum after the prompt",
      injected.startswith("SYS") and context_summary.SUMMARY_ADDENDUM_HEADER in injected
      and injected.rstrip().endswith("- x"))
check("inject_summary alone is the whole prompt when there is none",
      context_summary.inject_summary("", "## Goal\n- x").startswith(context_summary.SUMMARY_ADDENDUM_HEADER))

tr = context_summary.transcript_text([
    {"role": "user", "content": "hello"},
    {"role": "assistant", "content": "<think" + ">secret reasoning</think" + ">the answer"},
    {"role": "tool", "content": "[no output — exit 0]"},
])
check("transcript strips thinking", "secret reasoning" not in tr and "the answer" in tr, tr[:80])
check("transcript tags roles", tr.startswith("USER: hello") and "TOOL:" in tr)
long_tr = context_summary.transcript_text([{"role": "user", "content": "y" * 40000}])
check("transcript keeps the tail and marks the drop",
      long_tr.startswith("...(earlier turns dropped)") and len(long_tr) < 25000)

# ---- 2. save_context tool ----
row = tool_registry.entry("save_context")
check("registry row exists, everywhere, disableable",
      bool(row) and row["tier"] == "everywhere" and row["can_disable"] is True
      and row["modes"] == ["casual", "build"], str(row))
schema = next((t for t in main.TOOLS if t["function"]["name"] == "save_context"), None)
check("TOOLS has the save_context schema with a required summary",
      bool(schema) and schema["function"]["parameters"]["required"] == ["summary"])
check("save_context is in EVERYWHERE_TOOLS",
      "save_context" in {t["function"]["name"] for t in main.EVERYWHERE_TOOLS})
check("save_context is armed in casual and build",
      "save_context" in {t["function"]["name"] for t in
                         tool_registry.armed_tools(False, main.TOOLS, main.EVERYWHERE_TOOLS)}
      and "save_context" in {t["function"]["name"] for t in
                             tool_registry.armed_tools(True, main.TOOLS, main.EVERYWHERE_TOOLS)})


def make_ctx(conv_id, code_mode, armed=("save_context",), tool_names=None):
    return agent_loop.ToolContext(
        conversation_id=conv_id, model="m", engine=None, sys_prompt="", temperature=0.7,
        context_length=0, think=False, tools=None, armed=set(armed),
        tool_names=frozenset(tool_names if tool_names is not None else armed),
        code_mode=code_mode,
    )


out = asyncio.run(agent_loop.execute_tool(
    "save_context", {"summary": "## Goal\n- ship it"}, make_ctx(casual["id"], False)))
check("save_context writes the casual summary file",
      out.result_text.startswith("[context saved]")
      and context_summary.read_summary(casual["id"], False).strip() == "## Goal\n- ship it",
      out.result_text[:120])
check("save_context result names the path and char count",
      str(casual_path) in out.result_text and "chars" in out.result_text)

out = asyncio.run(agent_loop.execute_tool(
    "save_context", {"summary": "## Goal\n- project summary"}, make_ctx(build["id"], True)))
check("save_context in build mode writes the project AGENTS.md",
      out.result_text.startswith("[context saved]")
      and (workspace.project_dir() / "AGENTS.md").read_text(encoding="utf-8").strip()
      == "## Goal\n- project summary", out.result_text[:120])

before = context_summary.read_summary(casual["id"], False)
out = asyncio.run(agent_loop.execute_tool("save_context", {"summary": "  "}, make_ctx(casual["id"], False)))
check("save_context rejects an empty summary",
      out.result_text.startswith("[save_context rejected") and out.result.get("exit") == 1,
      out.result_text[:120])
check("rejected save_context left the file untouched",
      context_summary.read_summary(casual["id"], False) == before)

client.patch("/api/settings", json={"disabled_tools": ["save_context"]})
out = asyncio.run(agent_loop.execute_tool(
    "save_context", {"summary": "## Goal\n- nope"},
    make_ctx(casual["id"], False, armed=(), tool_names=("save_context",))))
check("disabled save_context is refused by the tier gate",
      "is disabled" in out.result_text and "nope" not in context_summary.read_summary(casual["id"], False),
      out.result_text[:120])
client.patch("/api/settings", json={"disabled_tools": []})

# ---- 3. threshold events on the chat wire ----
captured = {}
plan = {"call": None, "prompt_tokens": 0, "summary_error": False}
SUMMARY_TEXT = "# AGENTS.md — conversation context\n\n## Goal\n- fork it\n\n## Decisions\n- summary only\n"


async def fake_supports_tools(model):
    return True


async def fake_supports_vision(model):
    return False


async def fake_supports_think(model):
    return False


async def fake_ctx(model):
    return 8192


async def fake_stream_chat(model, messages, system_prompt="", temperature=0.7, num_ctx=0,
                           tools=None, think=None, max_tokens=0):
    captured["system"] = system_prompt or ""
    captured["tools"] = [t["function"]["name"] for t in (tools or [])]
    captured["messages"] = messages
    first = (messages[0].get("content") or "") if messages else ""
    if "Rewrite this conversation" in first:
        if plan["summary_error"]:
            yield {"error": "summary engine down"}
            return
        yield {"delta": SUMMARY_TEXT}
        yield {"done": True, "eval_count": 5}
        return
    stats = {"prompt_tokens": plan["prompt_tokens"], "num_ctx": 0, "eval_count": 1}
    if plan["call"] and not any(m.get("role") == "tool" for m in messages):
        name, args = plan["call"]
        yield {"tool_calls": [{"function": {"name": name, "arguments": args}}]}
        yield {"stats": stats}
        yield {"done": True, "eval_count": 3}
    else:
        yield {"delta": "ok"}
        yield {"stats": stats}
        yield {"done": True, "eval_count": 1}


ollama.stream_chat = fake_stream_chat
ollama.model_supports_tools = fake_supports_tools
ollama.model_supports_vision = fake_supports_vision
ollama.model_supports_think = fake_supports_think
ollama.model_context_length = fake_ctx
main.ollama.stream_chat = fake_stream_chat


def chat(conv_id, code_mode, text="hi", call=None, prompt_tokens=0):
    captured.clear()
    plan["call"] = call
    plan["prompt_tokens"] = prompt_tokens
    r = client.post("/api/chat", json={
        "conversation_id": conv_id, "content": text, "model": "m",
        "tools": True, "code_mode": code_mode, "think": "off",
    })
    assert r.status_code == 200, r.text
    return [json.loads(line) for line in r.text.splitlines() if line.strip()]


def warns(events):
    return [e["context_warn"] for e in events if "context_warn" in e]


ctx_conv = client.post("/api/conversations", json={"model": "m", "code_mode": False,
                                                   "context_length": 1000}).json()
events = chat(ctx_conv["id"], False, prompt_tokens=100)
check("below the warn threshold emits no context_warn", warns(events) == [], str(warns(events)))
events = chat(ctx_conv["id"], False, prompt_tokens=850)
w = warns(events)
check("80% emits context_warn level warn",
      len(w) == 1 and w[0]["level"] == "warn" and w[0]["used"] == 850 and w[0]["limit"] == 1000
      and abs(w[0]["pct"] - 0.85) < 1e-6, str(w))
check("context_warn rides before done",
      [i for i, e in enumerate(events) if "context_warn" in e][0]
      < [i for i, e in enumerate(events) if "done" in e][0])
events = chat(ctx_conv["id"], False, prompt_tokens=995)
w = warns(events)
check("99% emits context_warn level fork",
      len(w) == 1 and w[0]["level"] == "fork" and w[0]["used"] == 995, str(w))
events = chat(ctx_conv["id"], False, call=("get_datetime", {}), prompt_tokens=990)
w = warns(events)
check("context_warn fires once per level per request (two rounds, one event)",
      len(w) == 1 and w[0]["level"] == "fork", str(w))
check("tool round still ran", any("tool" in e for e in events))

events = chat(ctx_conv["id"], False, text="z" * 4000, prompt_tokens=0)
w = warns(events)
check("char/4 fallback estimate still crosses the threshold",
      len(w) == 1 and w[0]["used"] > 0 and w[0]["limit"] == 1000, str(w))

probe_conv = client.post("/api/conversations", json={"model": "m", "code_mode": False}).json()
events = chat(probe_conv["id"], False, prompt_tokens=7000)
w = warns(events)
check("no chat context_length -> capability-probe window (max_context 8192)",
      len(w) == 1 and w[0]["limit"] == 8192 and w[0]["level"] == "warn", str(w))

# ---- 4. fork route ----
store.add_message(casual["id"], "user", "build me a deck")
store.add_message(casual["id"], "assistant", "done — deck.pptx")
plan["summary_error"] = False
r = client.post(f"/api/conversations/{casual['id']}/fork")
check("fork returns 200", r.status_code == 200, r.text[:200])
body = r.json() if r.status_code == 200 else {}
forked = body.get("conversation") or {}
check("fork created a new conversation row", forked.get("id") not in (None, casual["id"]), str(forked.get("id")))
check("fork keeps the source mode + model",
      forked.get("code_mode") is False and forked.get("model") == "m", str(forked))
check("fork seeds the system prompt with the summary addendum",
      context_summary.SUMMARY_ADDENDUM_HEADER in (forked.get("system_prompt") or "")
      and "fork it" in (forked.get("system_prompt") or ""), (forked.get("system_prompt") or "")[:120])
check("fork copies no messages", store.get_messages(forked["id"]) == [])
check("fork reports the summary source + path",
      body.get("summary", {}).get("source") == "model"
      and body["summary"]["chars"] == len(SUMMARY_TEXT.strip())
      and body["summary"]["path"] == str(casual_path), str(body.get("summary")))
check("fork wrote the fresh summary to the casual file",
      context_summary.read_summary(casual["id"], False).strip() == SUMMARY_TEXT.strip())
check("old chat keeps its history", len(store.get_messages(casual["id"])) == 2)
check("old chat got forked_to", store.get_conversation(casual["id"])["forked_to"] == forked["id"])
check("new chat has no forked_to", store.get_conversation(forked["id"])["forked_to"] is None)
check("GET /api/conversations exposes forked_to",
      client.get(f"/api/conversations/{casual['id']}").json()["conversation"]["forked_to"] == forked["id"])

# stored-summary fallback when the summary turn fails
fallback = client.post("/api/conversations", json={"model": "m", "code_mode": False}).json()
store.add_message(fallback["id"], "user", "hello there")
context_summary.write_summary(fallback["id"], False, "## Goal\n- stored summary")
plan["summary_error"] = True
r = client.post(f"/api/conversations/{fallback['id']}/fork")
check("fork falls back to the stored summary when the summary turn fails",
      r.status_code == 200 and r.json()["summary"]["source"] == "stored"
      and "stored summary" in (r.json()["conversation"]["system_prompt"] or ""), r.text[:200])
plan["summary_error"] = False

# empty chat: no summary, prompt unchanged, fork still created
empty = client.post("/api/conversations", json={"model": "m", "code_mode": False}).json()
r = client.post(f"/api/conversations/{empty['id']}/fork")
check("forking an empty chat works with no summary",
      r.status_code == 200 and r.json()["summary"]["source"] == "none"
      and r.json()["conversation"]["system_prompt"] == "", r.text[:200])

r = client.post("/api/conversations/999999/fork")
check("fork of an unknown chat -> 404", r.status_code == 404, r.text[:120])

# build-mode fork writes the project AGENTS.md
store.add_message(build["id"], "user", "make the deck")
r = client.post(f"/api/conversations/{build['id']}/fork")
check("build-mode fork writes <project>/AGENTS.md",
      r.status_code == 200 and (workspace.project_dir() / "AGENTS.md").is_file()
      and "fork it" in (workspace.project_dir() / "AGENTS.md").read_text(encoding="utf-8"),
      r.text[:200])
check("build-mode fork keeps code_mode", r.json()["conversation"]["code_mode"] is True)

# ---- 5. settings ----
s = client.get("/api/settings").json()
check("context thresholds default to 0.80 / 0.99",
      abs(s.get("context_warn_pct", 0) - 0.80) < 1e-9 and abs(s.get("context_fork_pct", 0) - 0.99) < 1e-9,
      f"{s.get('context_warn_pct')}/{s.get('context_fork_pct')}")
r = client.patch("/api/settings", json={"context_warn_pct": 0.7})
check("PATCH context_warn_pct accepted",
      r.status_code == 200 and abs(client.get("/api/settings").json()["context_warn_pct"] - 0.7) < 1e-9,
      r.text[:120])
r = client.patch("/api/settings", json={"context_warn_pct": 0.995})
check("warn >= fork -> 422", r.status_code == 422, r.text[:120])
r = client.patch("/api/settings", json={"context_warn_pct": 0})
check("warn 0 -> 422", r.status_code == 422, r.text[:120])
r = client.patch("/api/settings", json={"context_warn_pct": 1})
check("warn 1 -> 422", r.status_code == 422, r.text[:120])
r = client.patch("/api/settings", json={"context_fork_pct": 0})
check("fork 0 -> 422", r.status_code == 422, r.text[:120])
r = client.patch("/api/settings", json={"context_fork_pct": 1.5})
check("fork 1.5 -> 422", r.status_code == 422, r.text[:120])
r = client.patch("/api/settings", json={"context_fork_pct": 0.95})
check("PATCH context_fork_pct accepted",
      r.status_code == 200 and abs(client.get("/api/settings").json()["context_fork_pct"] - 0.95) < 1e-9,
      r.text[:120])
check("rejected PATCHes left the thresholds untouched",
      abs(client.get("/api/settings").json()["context_warn_pct"] - 0.7) < 1e-9)
client.patch("/api/settings", json={"context_warn_pct": 0.8, "context_fork_pct": 0.99})

# ---- 6. prompt guidance ----
chat(casual["id"], False)
check("casual guidance names save_context when armed", "save_context" in captured["system"])
check("casual guidance offers save_context", "save_context" in captured["tools"])
chat(build["id"], True)
check("build directive carries the keep-AGENTS.md-current note",
      "keep AGENTS.md current" in captured["system"])
client.patch("/api/settings", json={"disabled_tools": ["save_context"]})
chat(casual["id"], False)
check("disabled save_context is not offered and not named",
      "save_context" not in captured["tools"] and "save_context" not in captured["system"])
chat(build["id"], True)
check("disabled save_context drops the build context note",
      "keep AGENTS.md current" not in captured["system"])
client.patch("/api/settings", json={"disabled_tools": []})

# ---- 7. store migration ----
with store._connect() as conn:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(conversations)").fetchall()}
check("conversations has a forked_to column", "forked_to" in cols, str(sorted(cols)))
updated = store.update_conversation(casual["id"], forked_to=forked["id"])
check("update_conversation accepts forked_to", updated["forked_to"] == forked["id"])

# ---- 8. frontend source ----
root = Path(__file__).resolve().parents[2]
api_src = (root / "frontend" / "src" / "api.js").read_text(encoding="utf-8")
app_src = (root / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")
check("api.js dispatches onContextWarn", "onContextWarn?.(obj.context_warn)" in api_src)
check("api.js exports forkConversation", "/fork`" in api_src and "forkConversation" in api_src)
check("App.jsx handles onContextWarn", "onContextWarn:" in app_src)
check("App.jsx banner has [ fork ] and [ dismiss ]",
      "[ fork ]" in app_src and "[ dismiss ]" in app_src)
check("App.jsx fork switches to the new chat",
      "async function forkChat" in app_src and "api.forkConversation(from)" in app_src
      and "setActiveId(conversation.id)" in app_src)
check("App.jsx /chats shows the forked marker", "→ forked" in app_src)

print()
if fails:
    print(f"FAILED {len(fails)} check(s):")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("all checks passed")
