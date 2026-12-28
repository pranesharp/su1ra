"""Repro: backend/agent_loop.py — the extracted tool dispatch + round loop.

Covers:
  1. execute_tool called directly (no HTTP): ws_ls, read_document, unknown
     tool, tier-gate refusal, disabled-tool refusal, request_resources.
  2. run_tool_loop called directly with a stub engine: yields tool_start ->
     tool -> delta -> done in order and writes the assistant tool_calls row +
     the tool row to the store.
  3. Parent path: POST /api/chat with the same scripted engine yields the
     same event sequence (ids stripped) as the direct run_tool_loop call.

Run:  XDG_DATA_HOME=$(mktemp -d) APPDATA=$(mktemp -d) .venv/Scripts/python.exe report/report/repro-agent-loop.py
"""
import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="su1ra-agent-loop-")
os.environ["XDG_DATA_HOME"] = TMP
os.environ["APPDATA"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

import store  # noqa: E402
store.init_db()

import agent_loop  # noqa: E402
import main  # noqa: E402
import ollama  # noqa: E402
import workspace  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL "), name, extra)
    if not cond:
        fails.append(name)


WS = Path(TMP) / "ws"
(WS / "proj").mkdir(parents=True)
(WS / "proj" / "hello.py").write_text("print('hi')\n", encoding="utf-8")
store.set_setting("workspace_root", str(WS))
workspace.set_active_project("proj")

conv = store.create_conversation(model="stub-model", title="agent-loop", code_mode=True)
CID = conv["id"]


def make_ctx(tools=None, armed=None, code_mode=True):
    tools = main.TOOLS if tools is None else tools
    return agent_loop.ToolContext(
        conversation_id=CID,
        model="stub-model",
        engine=None,
        sys_prompt="",
        temperature=0.7,
        context_length=0,
        think=None,
        tools=tools,
        armed={t["function"]["name"] for t in tools} if armed is None else set(armed),
        tool_names=main._TOOL_NAMES,
        code_mode=code_mode,
    )


# ---- 1. execute_tool called directly ----
async def direct_checks():
    ctx = make_ctx()
    out = await agent_loop.execute_tool("ws_ls", {"path": ""}, ctx)
    check("execute_tool ws_ls ok",
          bool(out.result) and out.result["exit"] == 0 and "hello.py" in out.result_text,
          out.result_text[:80])
    out = await agent_loop.execute_tool("read_document", {"doc": 1}, ctx)
    check("execute_tool read_document no-doc text",
          "no document [doc 1]" in out.result_text, out.result_text[:80])
    out = await agent_loop.execute_tool("nonsense_tool", {}, ctx)
    check("execute_tool tier gate refuses an unarmed name",
          out.result is None and "not available in this mode" in out.result_text,
          out.result_text[:80])
    ctx_armed_unknown = make_ctx(tools=main.TOOLS, armed={"nonsense_tool"})
    out = await agent_loop.execute_tool("nonsense_tool", {}, ctx_armed_unknown)
    check("execute_tool unknown-tool fallback",
          out.result_text.startswith("Unknown tool: nonsense_tool"), out.result_text[:80])

    casual_armed = {t["function"]["name"] for t in main.EVERYWHERE_TOOLS}
    ctx_casual = make_ctx(tools=main.EVERYWHERE_TOOLS, armed=casual_armed, code_mode=False)
    out = await agent_loop.execute_tool("ws_ls", {"path": ""}, ctx_casual)
    check("execute_tool tier gate refusal",
          out.result is None and "not available in this mode" in out.result_text,
          out.result_text[:80])

    store.set_setting("disabled_tools", json.dumps(["web_search"]))
    ctx_disabled = make_ctx(tools=main.EVERYWHERE_TOOLS,
                            armed=casual_armed - {"web_search"}, code_mode=False)
    out = await agent_loop.execute_tool("web_search", {"query": "x"}, ctx_disabled)
    check("execute_tool disabled-tool refusal",
          "is disabled (Extensions" in out.result_text, out.result_text[:80])
    store.set_setting("disabled_tools", "[]")

    out = await agent_loop.execute_tool(
        "request_resources", {"items": [{"topic": "ctypes", "why": "win32"}]}, ctx)
    pending = store.get_pending_resource_request(CID)
    check("execute_tool request_resources stores request",
          bool(out.result) and out.result["exit"] == 0 and pending is not None,
          out.result_text[:80])


asyncio.run(direct_checks())


# ---- 2. run_tool_loop called directly ----
PLAN = [
    [{"tool_calls": [{"function": {"name": "ws_ls", "arguments": {"path": ""}}}]},
     {"done": True, "eval_count": 5}],
    [{"delta": "Here you go."}, {"done": True, "eval_count": 9}],
]


class StubEngine:
    name = "stub"

    def __init__(self, plan):
        self.plan = plan
        self.calls = 0

    async def stream_chat(self, model, messages, system_prompt="", temperature=0.7,
                          num_ctx=0, tools=None, think=None, max_tokens=None):
        step = self.plan[self.calls] if self.calls < len(self.plan) else [{"delta": "fallback"}, {"done": True}]
        self.calls += 1
        for ev in step:
            yield ev


async def run_direct():
    ctx = make_ctx()
    ctx.engine = StubEngine(PLAN)
    working = [{"role": "user", "content": "list files"}]
    events = []
    async for ev in agent_loop.run_tool_loop(ctx, working):
        events.append(ev)
    return events, working


direct_events, direct_working = asyncio.run(run_direct())


def event_kind(ev):
    for k in ("tool_start", "tool", "delta", "done"):
        if k in ev:
            return k
    return "other"


kinds = [event_kind(e) for e in direct_events]
check("run_tool_loop event order", kinds == ["tool_start", "tool", "delta", "done"], str(kinds))
check("run_tool_loop tool event output",
      "hello.py" in direct_events[1]["tool"]["output"], direct_events[1]["tool"]["output"][:80])
check("run_tool_loop working ends with tool message",
      direct_working[-1]["role"] == "tool" and "hello.py" in direct_working[-1]["content"])
msgs = store.get_messages(CID)
check("run_tool_loop saved assistant tool_calls row",
      any(m["role"] == "assistant" and m.get("tool_calls") for m in msgs))
check("run_tool_loop saved tool row",
      any(m["role"] == "tool" and "hello.py" in m["content"] for m in msgs))


# ---- 3. parent /api/chat path yields the same event sequence ----
calls = {"n": 0}


async def fake_stream_chat(model, messages, system_prompt="", temperature=0.7, num_ctx=0,
                           tools=None, think=None, max_tokens=0):
    step = PLAN[calls["n"]] if calls["n"] < len(PLAN) else [{"delta": "fallback"}, {"done": True}]
    calls["n"] += 1
    for ev in step:
        yield ev


async def fake_supports_tools(model):
    return True


ollama.stream_chat = fake_stream_chat
ollama.model_supports_tools = fake_supports_tools
main.ollama.stream_chat = fake_stream_chat

client = TestClient(main.app)
conv2 = store.create_conversation(model="stub-model", title="parent", code_mode=True)
parent_events = []
with client.stream("POST", "/api/chat", json={
    "conversation_id": conv2["id"],
    "content": "list files",
    "model": "stub-model",
    "tools": True,
    "code_mode": True,
    "think": "on",
}) as resp:
    check("parent chat status 200", resp.status_code == 200)
    for line in resp.iter_lines():
        if line:
            parent_events.append(json.loads(line))


def strip_ids(ev):
    if "tool" in ev:
        ev = dict(ev)
        ev["tool"] = {k: v for k, v in ev["tool"].items() if k != "id"}
    if "done" in ev:
        ev = {k: v for k, v in ev.items() if k != "assistant_id"}
    return ev


parent_seq = [strip_ids(e) for e in parent_events if "user_id" not in e]
direct_seq = [strip_ids(e) for e in direct_events]
check("parent event sequence == direct run_tool_loop sequence",
      parent_seq == direct_seq, f"{len(parent_seq)} vs {len(direct_seq)}")

print("\n" + ("ALL CHECKS PASSED" if not fails else f"FAILURES: {fails}"))
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if fails else 0)
