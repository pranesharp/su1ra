"""Repro: call_subagent (Phase B) — nested agent loop on the parent model.

Covers:
  1. Registration: registry row + TOOLS + EVERYWHERE_TOOLS; offered in casual
     and build via /api/chat.
  2. Nested loop: fresh working list, parent model, sub-agent system prompt,
     think off by default; subagent_start/tool/done events; no sub-agent
     stream chunks leak into the parent stream; result format (header +
     answer + trace).
  3. Tool subset: no call_subagent/ws_cd/request_resources; read vs build
     mode; disabled_tools respected; mode=build refused in casual; missing
     task refused; Phase C model/think/engine resolution (per-call arg >
     subagent_model/subagent_think/subagent_base_url setting > parent/false).
  4. DB isolation: only the parent's rows + the single tool row; the
     sub-agent transcript is not saved.
  5. Recursion: sub-agent's armed set has no call_subagent; a sub-agent call
     to call_subagent is refused by the tier gate; depth guard.
  6. Limits: max_rounds (default 3, hard cap 5), timeout, output cap.
  7. Cancel: closing the parent loop mid-subagent cancels the nested loop and
     saves no sub-agent rows.
  8. /api/chat NDJSON: subagent_* events on the wire, parent answer intact.
 12. Empty-label draft filter: PATCH rejects label-less drafts (422); the
     SettingsModal validSubProfiles filter guards every commit in source and
     in the built bundle (node eval of the minified filter).

Run:  XDG_DATA_HOME=$(mktemp -d) APPDATA=$(mktemp -d) .venv/Scripts/python.exe report/report/repro-subagent.py
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="su1ra-subagent-")
os.environ["XDG_DATA_HOME"] = TMP
os.environ["APPDATA"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

import store  # noqa: E402
store.init_db()

import agent_loop  # noqa: E402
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


WS = Path(TMP) / "ws"
(WS / "proj").mkdir(parents=True)
(WS / "proj" / "hello.py").write_text("print('hi')\n", encoding="utf-8")
store.set_setting("workspace_root", str(WS))
workspace.set_active_project("proj")


def new_conv(tag):
    return store.create_conversation(model="stub-model", title=tag, code_mode=True)["id"]


def mode_tools(code_mode):
    return tool_registry.armed_tools(code_mode, main.TOOLS, main.EVERYWHERE_TOOLS)


def make_ctx(cid, engine=None, code_mode=True, tools=None, armed=None, depth=0):
    if tools is None:
        tools = mode_tools(code_mode)
    if armed is None:
        armed = {t["function"]["name"] for t in tools}
    return agent_loop.ToolContext(
        conversation_id=cid,
        model="stub-model",
        engine=engine,
        sys_prompt="",
        temperature=0.7,
        context_length=0,
        think=None,
        tools=tools,
        armed=set(armed),
        tool_names=main._TOOL_NAMES,
        code_mode=code_mode,
        depth=depth,
    )


class ScriptEngine:
    """Scripted engine: each stream_chat call pops the next step list and
    records what it was asked (model, messages, tools, system prompt, think).
    A step item {"__sleep": s} awaits s seconds (timeout/cancel tests)."""
    name = "stub"

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    async def stream_chat(self, model, messages, system_prompt="", temperature=0.7,
                          num_ctx=0, tools=None, think=None, max_tokens=None):
        self.calls.append({
            "model": model,
            "messages": [dict(m) for m in messages],
            "system_prompt": system_prompt,
            "tools": [t["function"]["name"] for t in (tools or [])],
            "think": think,
        })
        step = self.script.pop(0) if self.script else [{"delta": "fallback"}, {"done": True}]
        for ev in step:
            if isinstance(ev, dict) and "__sleep" in ev:
                await asyncio.sleep(ev["__sleep"])
                continue
            yield ev


def tool_step(name="ws_ls", args=None):
    return [{"tool_calls": [{"function": {"name": name, "arguments": args or {"path": ""}}}]},
            {"done": True, "eval_count": 4}]


def call_subagent_step(args):
    return [{"tool_calls": [{"function": {"name": "call_subagent", "arguments": args}}]},
            {"done": True, "eval_count": 3}]


def answer_step(text):
    return [{"delta": text}, {"done": True, "eval_count": 6}]


def event_kind(ev):
    for k in ("tool_start", "subagent_start", "subagent_tool", "subagent_done",
              "tool", "delta", "done", "error"):
        if k in ev:
            return k
    return "other"


READ_SET = {"ws_ls", "ws_read", "read_document", "web_search", "fetch_url",
            "run_python", "run_shell", "get_datetime"}
BUILD_EXTRA = {"ws_write", "ws_edit", "ws_mkdir", "build_pptx", "build_xlsx",
               "build_docx", "build_pdf"}
CASUAL_READ = {"read_document", "web_search", "fetch_url", "run_python",
               "run_shell", "get_datetime"}


async def run_parent(cid, script, code_mode=True, tools=None, armed=None):
    engine = ScriptEngine(script)
    ctx = make_ctx(cid, engine=engine, code_mode=code_mode, tools=tools, armed=armed)
    working = [{"role": "user", "content": "parent question"}]
    events = []
    async for ev in agent_loop.run_tool_loop(ctx, working):
        events.append(ev)
    return engine, events, working


async def sub_tools_for(arguments, code_mode=True, tools=None, armed=None):
    """Run ONE call_subagent through execute_tool with a no-tool sub-agent and
    return (sub-agent offered tool names, outcome, engine calls)."""
    cid = new_conv("subtools")
    engine = ScriptEngine([answer_step("ok")])
    ctx = make_ctx(cid, engine=engine, code_mode=code_mode, tools=tools, armed=armed)
    out = await agent_loop.execute_tool("call_subagent", arguments, ctx)
    return (engine.calls[0]["tools"] if engine.calls else None), out, engine


async def main_async():
    # ---- 1. registration ----
    row = tool_registry.entry("call_subagent")
    check("registry row exists", row is not None)
    check("registry row: everywhere / casual+build / disableable",
          bool(row) and row["tier"] == "everywhere" and row["modes"] == ["casual", "build"]
          and row["can_disable"] is True, str(row))
    names = [t["function"]["name"] for t in main.TOOLS]
    check("TOOLS has call_subagent", "call_subagent" in names)
    check("EVERYWHERE_TOOLS has call_subagent",
          "call_subagent" in {t["function"]["name"] for t in main.EVERYWHERE_TOOLS})
    spec = next(t for t in main.TOOLS if t["function"]["name"] == "call_subagent")
    params = spec["function"]["parameters"]
    check("schema requires only task", params.get("required") == ["task"], str(params.get("required")))
    check("schema properties",
          set(params["properties"]) == {"task", "profile", "model", "mode", "context", "max_rounds", "timeout_s", "think"},
          str(sorted(params["properties"])))
    check("schema mode enum read|build", params["properties"]["mode"].get("enum") == ["read", "build"])
    check("description explains delegation + fresh context",
          "sub-agent" in spec["function"]["description"].lower()
          and "fresh" in spec["function"]["description"].lower())

    # ---- 2. nested loop: fresh context, parent model, events, format, DB ----
    cid = new_conv("main")
    script = [
        call_subagent_step({"task": "list the project files", "mode": "read"}),
        tool_step("ws_ls", {"path": ""}),
        answer_step("The project contains hello.py."),
        answer_step("Done: hello.py is there."),
    ]
    engine, events, working = await run_parent(cid, script)
    kinds = [event_kind(e) for e in events]
    check("event order: tool_start, subagent_start, subagent_tool, subagent_done, tool, delta, done",
          kinds == ["tool_start", "subagent_start", "subagent_tool", "subagent_done", "tool", "delta", "done"],
          str(kinds))
    check("4 engine calls (parent, sub round 1, sub round 2, parent round 2)",
          len(engine.calls) == 4, str(len(engine.calls)))
    sub_call = engine.calls[1]
    check("sub-agent runs on the parent model", sub_call["model"] == "stub-model", sub_call["model"])
    check("sub-agent working list is FRESH (only the task, no parent history)",
          sub_call["messages"] == [{"role": "user", "content": "Task: list the project files"}],
          str(sub_call["messages"])[:160])
    check("sub-agent gets the focused system prompt",
          sub_call["system_prompt"].startswith("You are a focused sub-agent"),
          sub_call["system_prompt"][:60])
    check("sub-agent think defaults to off", sub_call["think"] is False, str(sub_call["think"]))
    check("sub-agent system prompt carries workspace info",
          "Workspace: ROOT=" in sub_call["system_prompt"])
    check("sub-agent tool subset (read mode, build parent) == READ_SET",
          set(sub_call["tools"]) == READ_SET, str(sorted(sub_call["tools"])))
    check("sub-agent subset excludes call_subagent / ws_cd / request_resources",
          not ({"call_subagent", "ws_cd", "request_resources"} & set(sub_call["tools"])))
    check("sub-agent subset excludes write/build tools in read mode",
          not (BUILD_EXTRA & set(sub_call["tools"])))
    deltas = [e["delta"] for e in events if "delta" in e]
    check("no sub-agent stream chunk leaks into the parent stream",
          deltas == ["Done: hello.py is there."], str(deltas))
    tool_ev = next(e["tool"] for e in events if "tool" in e)
    out = tool_ev["output"]
    check("tool event is call_subagent, exit 0", tool_ev["name"] == "call_subagent" and tool_ev["exit"] == 0,
          f"{tool_ev['name']} exit={tool_ev['exit']}")
    check("result header format", out.startswith("[subagent · stub-model · 2 rounds · 1 tool call]"),
          out.splitlines()[0])
    check("result contains the sub-agent's final answer", "The project contains hello.py." in out)
    check("result ends with the compact trace", out.endswith('[trace: ws_ls(".") ok]'), out.splitlines()[-1])
    check("subagent_start event payload",
          events[1]["subagent_start"]["model"] == "stub-model"
          and events[1]["subagent_start"]["task"] == "list the project files"
          and bool(events[1]["subagent_start"]["id"]))
    check("subagent_tool event payload",
          events[2]["subagent_tool"]["name"] == "ws_ls"
          and events[2]["subagent_tool"]["summary"] == 'ws_ls(".") ok'
          and events[2]["subagent_tool"]["id"] == events[1]["subagent_start"]["id"])
    check("subagent_done event payload",
          events[3]["subagent_done"]["rounds"] == 2 and events[3]["subagent_done"]["tool_calls"] == 1
          and events[3]["subagent_done"]["status"] == "ok"
          and events[3]["subagent_done"]["id"] == events[1]["subagent_start"]["id"])
    parent_round2 = engine.calls[3]["messages"]
    check("parent sees the sub-agent result as a tool message",
          any(m.get("role") == "tool" and m.get("content") == out for m in parent_round2))
    # DB isolation
    msgs = store.get_messages(cid)
    check("DB: exactly 3 rows (assistant tool_calls, tool, assistant)",
          len(msgs) == 3, str([(m["role"], m["content"][:30]) for m in msgs]))
    check("DB: assistant tool_calls row names call_subagent",
          msgs[0]["role"] == "assistant" and msgs[0]["tool_calls"]
          and msgs[0]["tool_calls"][0]["function"]["name"] == "call_subagent")
    check("DB: single tool row holds the subagent result",
          msgs[1]["role"] == "tool" and msgs[1]["content"] == out)
    check("DB: sub-agent transcript NOT saved (no assistant row with its answer)",
          not any(m["role"] == "assistant" and "The project contains hello.py." in (m["content"] or "")
                  for m in msgs))
    check("DB: sub-agent tool row NOT saved (no ws_ls output row)",
          not any(m["role"] == "tool" and (m["content"] or "").startswith("[./]") for m in msgs))
    check("DB: parent final answer saved", msgs[2]["content"] == "Done: hello.py is there.")

    # ---- 3. tool subsets ----
    tools, out, _ = await sub_tools_for({"task": "t", "mode": "build"}, code_mode=True)
    check("build parent + mode build: adds write/build tools, still no ws_cd/request_resources/call_subagent",
          set(tools) == READ_SET | BUILD_EXTRA, str(sorted(tools)))
    tools, out, _ = await sub_tools_for({"task": "t", "mode": "read"}, code_mode=False)
    check("casual parent + mode read: everywhere read set only (no ws_ls/ws_read)",
          set(tools) == CASUAL_READ, str(sorted(tools)))
    tools, out, eng = await sub_tools_for({"task": "t", "mode": "build"}, code_mode=False)
    check("casual parent + mode build: refused, no sub-agent call",
          "only available in build mode" in out.result_text and not eng.calls, out.result_text[:90])
    tools, out, eng = await sub_tools_for({"mode": "read"}, code_mode=True)
    check("missing task: refused with teaching message, no sub-agent call",
          "'task' is required" in out.result_text and not eng.calls, out.result_text[:90])
    # ---- 3b. Phase C: model / think / engine resolution ----
    tools, out, eng = await sub_tools_for({"task": "t", "model": "some-other-model"}, code_mode=True)
    check("per-call model arg overrides the parent model",
          eng.calls[0]["model"] == "some-other-model", eng.calls[0]["model"])
    check("header shows the per-call model",
          out.result_text.startswith("[subagent · some-other-model · "), out.result_text.splitlines()[0])
    store.set_setting("subagent_model", "setting-model")
    tools, out, eng = await sub_tools_for({"task": "t"}, code_mode=True)
    check("subagent_model setting used when no per-call model",
          eng.calls[0]["model"] == "setting-model", eng.calls[0]["model"])
    check("header shows the setting model",
          out.result_text.startswith("[subagent · setting-model · "), out.result_text.splitlines()[0])
    tools, out, eng = await sub_tools_for({"task": "t", "model": "call-model"}, code_mode=True)
    check("per-call model arg overrides subagent_model setting",
          eng.calls[0]["model"] == "call-model", eng.calls[0]["model"])
    store.set_setting("subagent_model", "")
    tools, out, eng = await sub_tools_for({"task": "t", "context": "extra background"}, code_mode=True)
    check("context arg appended to the sub-agent's user message",
          "extra background" in eng.calls[0]["messages"][0]["content"]
          and eng.calls[0]["messages"][0]["content"].startswith("Task: t"))
    tools, out, eng = await sub_tools_for({"task": "t", "think": True}, code_mode=True)
    check("think arg forwarded", eng.calls[0]["think"] is True, str(eng.calls[0]["think"]))
    store.set_setting("subagent_think", "medium")
    tools, out, eng = await sub_tools_for({"task": "t"}, code_mode=True)
    check("subagent_think setting used when no per-call think",
          eng.calls[0]["think"] == "medium", str(eng.calls[0]["think"]))
    tools, out, eng = await sub_tools_for({"task": "t", "think": False}, code_mode=True)
    check("per-call think=false overrides subagent_think setting",
          eng.calls[0]["think"] is False, str(eng.calls[0]["think"]))
    store.set_setting("subagent_think", "ultra")
    tools, out, eng = await sub_tools_for({"task": "t"}, code_mode=True)
    check("subagent_think alias ultra -> True", eng.calls[0]["think"] is True, str(eng.calls[0]["think"]))
    store.set_setting("subagent_think", "bogus")
    tools, out, eng = await sub_tools_for({"task": "t"}, code_mode=True)
    check("invalid subagent_think setting degrades to False", eng.calls[0]["think"] is False, str(eng.calls[0]["think"]))
    store.set_setting("subagent_think", "")
    # engine resolution: empty base_url -> parent engine; set -> OpenAICompat
    cid = new_conv("eng")
    parent_engine = ScriptEngine([answer_step("ok")])
    ctx = make_ctx(cid, engine=parent_engine, code_mode=True)
    check("empty subagent_base_url -> parent engine",
          agent_loop.resolve_subagent_engine(ctx) is parent_engine)
    store.set_setting("subagent_base_url", "http://127.0.0.1:59999/v1")
    eng_obj = agent_loop.resolve_subagent_engine(ctx)
    check("subagent_base_url builds an OpenAICompat engine",
          getattr(eng_obj, "name", "") == "openai_compat"
          and "127.0.0.1:59999" in getattr(eng_obj, "base_url", ""),
          f"{getattr(eng_obj, 'name', '?')} {getattr(eng_obj, 'base_url', '?')}")
    store.set_setting("compat_api_key", "sk-test-key")
    captured = {}
    real_get_engine = agent_loop.engine_registry.get_engine
    sub_engine = ScriptEngine([answer_step("sub answer from remote")])
    def fake_get_engine(provider=None, base_url=None, api_key=None):
        captured.update(provider=provider, base_url=base_url, api_key=api_key)
        return sub_engine
    agent_loop.engine_registry.get_engine = fake_get_engine
    try:
        cid = new_conv("eng-route")
        parent_engine = ScriptEngine([call_subagent_step({"task": "remote task", "model": "remote-model"}), answer_step("parent done")])
        ctx = make_ctx(cid, engine=parent_engine, code_mode=True)
        working = [{"role": "user", "content": "parent question"}]
        events = []
        async for ev in agent_loop.run_tool_loop(ctx, working):
            events.append(ev)
        check("sub-agent routed to the subagent_base_url engine (parent engine untouched)",
              len(sub_engine.calls) == 1 and len(parent_engine.calls) == 2
              and sub_engine.calls[0]["model"] == "remote-model",
              f"sub={len(sub_engine.calls)} parent={len(parent_engine.calls)}")
        check("get_engine called with openai_compat + base_url + compat_api_key",
              captured == {"provider": "openai_compat", "base_url": "http://127.0.0.1:59999/v1", "api_key": "sk-test-key"},
              str(captured))
        tool_ev = next(e["tool"] for e in events if "tool" in e)
        check("result header shows the remote model",
              tool_ev["output"].startswith("[subagent · remote-model · 1 round · 0 tool calls]"),
              tool_ev["output"].splitlines()[0])
    finally:
        agent_loop.engine_registry.get_engine = real_get_engine
        store.set_setting("subagent_base_url", "")
        store.set_setting("compat_api_key", "")
    # disabled_tools
    store.set_setting("disabled_tools", json.dumps(["web_search", "ws_read"]))
    tools, out, _ = await sub_tools_for({"task": "t", "mode": "build"},
                                        code_mode=True, tools=mode_tools(True))
    check("disabled_tools respected in the sub-agent subset",
          "web_search" not in tools and "ws_read" not in tools and "ws_ls" in tools, str(sorted(tools)))
    # even a hand-built parent armed set that still lists a disabled tool
    tools, out, _ = await sub_tools_for({"task": "t", "mode": "read"}, code_mode=True,
                                        tools=main.TOOLS,
                                        armed={t["function"]["name"] for t in main.TOOLS})
    check("disabled_tools subtracted even if parent armed still lists them",
          "web_search" not in tools and "ws_read" not in tools, str(sorted(tools)))
    store.set_setting("disabled_tools", "[]")

    # ---- 4. recursion ----
    cid = new_conv("recurse")
    script = [
        call_subagent_step({"task": "try to recurse"}),
        tool_step("call_subagent", {"task": "inner"}),
        answer_step("Sub-agent could not recurse."),
        answer_step("Parent done."),
    ]
    engine, events, _ = await run_parent(cid, script)
    sub_tools = engine.calls[1]["tools"]
    check("sub-agent armed set has no call_subagent", "call_subagent" not in sub_tools)
    sub_starts = [e for e in events if "subagent_start" in e]
    check("only ONE subagent_start event (no nested sub-agent)", len(sub_starts) == 1, str(len(sub_starts)))
    tool_ev = next(e["tool"] for e in events if "tool" in e)
    check("sub-agent's call_subagent attempt refused (trace shows it failed)",
          "call_subagent error" in tool_ev["output"],
          tool_ev["output"].splitlines()[-1])
    cid_gate = new_conv("gate")
    gate_engine = ScriptEngine([answer_step("should not run")])
    gate_ctx = make_ctx(cid_gate, engine=gate_engine, code_mode=True,
                        tools=[t for t in main.TOOLS if t["function"]["name"] in READ_SET])
    gate_out = await agent_loop.execute_tool("call_subagent", {"task": "inner"}, gate_ctx)
    check("tier gate refuses call_subagent when it is not armed (sub-agent armed set)",
          "not available in this mode" in gate_out.result_text and not gate_engine.calls,
          gate_out.result_text[:90])
    check("sub-agent still returns its answer after the refused call",
          "Sub-agent could not recurse." in tool_ev["output"])
    msgs = store.get_messages(cid)
    check("DB: refused nested call wrote no extra rows", len(msgs) == 3, str(len(msgs)))
    # depth guard (second line of defence)
    cid = new_conv("depth")
    engine = ScriptEngine([answer_step("should not run")])
    ctx = make_ctx(cid, engine=engine, depth=1)
    out = await agent_loop.execute_tool("call_subagent", {"task": "x"}, ctx)
    check("depth guard refuses a depth-1 call_subagent",
          "depth limit 1" in out.result_text and not engine.calls, out.result_text[:90])

    # ---- 5. limits: round cap ----
    cid = new_conv("rounds2")
    script = [
        call_subagent_step({"task": "loop", "max_rounds": 2}),
        tool_step(), tool_step(),
        answer_step("stopped at the cap"),
        answer_step("parent done"),
    ]
    engine, events, _ = await run_parent(cid, script)
    tool_ev = next(e["tool"] for e in events if "tool" in e)
    check("max_rounds=2: sub-agent made 2 tool calls and stopped",
          "· 3 rounds · 2 tool calls]" in tool_ev["output"], tool_ev["output"].splitlines()[0])
    check("max_rounds=2: budget round runs without tools",
          len(engine.calls) == 5 and engine.calls[3]["tools"] == [],
          f"calls={len(engine.calls)} budget_tools={engine.calls[3]['tools'] if len(engine.calls) > 3 else '?'}")
    check("max_rounds=2: budget note appended to the sub-agent context",
          any("tool budget used up" in (m.get("content") or "") for m in engine.calls[3]["messages"]))
    check("max_rounds=2: sub-agent answer returned", "stopped at the cap" in tool_ev["output"])

    cid = new_conv("rounds99")
    script = [call_subagent_step({"task": "loop hard", "max_rounds": 99})] + [tool_step() for _ in range(5)] + [
        answer_step("hard cap reached"),
        answer_step("parent done"),
    ]
    engine, events, _ = await run_parent(cid, script)
    tool_ev = next(e["tool"] for e in events if "tool" in e)
    check("max_rounds=99 clamps to the hard cap 5",
          "· 6 rounds · 5 tool calls]" in tool_ev["output"], tool_ev["output"].splitlines()[0])
    check("hard cap: 5 tool rounds + 1 budget round = 6 sub-agent stream calls",
          len(engine.calls) == 8 and engine.calls[6]["tools"] == [],
          f"calls={len(engine.calls)} budget_tools={engine.calls[6]['tools'] if len(engine.calls) > 6 else '?'}")

    # ---- 6. timeout ----
    cid = new_conv("timeout")
    script = [
        call_subagent_step({"task": "slow", "timeout_s": 1}),
        [{"__sleep": 5}, {"delta": "too late"}, {"done": True}],
        answer_step("parent continued"),
    ]
    t0 = time.perf_counter()
    engine, events, _ = await run_parent(cid, script)
    elapsed = time.perf_counter() - t0
    tool_ev = next(e["tool"] for e in events if "tool" in e)
    done_ev = next(e["subagent_done"] for e in events if "subagent_done" in e)
    check("timeout stops the sub-agent near timeout_s (not the 5s sleep)",
          0.8 <= elapsed < 3.5, f"{elapsed:.2f}s")
    check("timeout: subagent_done status=timeout", done_ev["status"] == "timeout", str(done_ev))
    check("timeout: result says timed out + no trace + exit 1",
          "[timed out after 1s" in tool_ev["output"] and "[trace: none]" in tool_ev["output"]
          and tool_ev["exit"] == 1, tool_ev["output"].replace("\n", " | ")[:140])
    check("timeout: parent loop continues to its answer",
          any(e.get("delta") == "parent continued" for e in events))
    check("timeout: no sub-agent rows in the DB", len(store.get_messages(cid)) == 3,
          str(len(store.get_messages(cid))))

    # ---- 7. output cap ----
    cid = new_conv("cap")
    big = "x" * 20000
    script = [
        call_subagent_step({"task": "write a lot"}),
        answer_step(big),
        answer_step("parent done"),
    ]
    engine, events, _ = await run_parent(cid, script)
    tool_ev = next(e["tool"] for e in events if "tool" in e)
    out = tool_ev["output"]
    check("output capped at 8000 chars", len(out) <= 8000, str(len(out)))
    check("output cap keeps header, truncation marker and trace",
          out.startswith("[subagent · stub-model · 1 round · 0 tool calls]")
          and "[sub-agent answer truncated]" in out and out.endswith("[trace: none]"),
          out[:60] + " ... " + out[-40:])

    # ---- 8. cancel ----
    cid = new_conv("cancel")
    script = [
        call_subagent_step({"task": "slow task"}),
        [{"__sleep": 5}, {"delta": "never"}, {"done": True}],
    ]
    engine = ScriptEngine(script)
    ctx = make_ctx(cid, engine=engine)
    working = [{"role": "user", "content": "parent question"}]
    loop = agent_loop.run_tool_loop(ctx, working)
    seen = []
    t0 = time.perf_counter()
    async for ev in loop:
        seen.append(ev)
        if "subagent_start" in ev:
            break
    await loop.aclose()
    elapsed = time.perf_counter() - t0
    leftover = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
    check("cancel: parent loop closed mid-subagent promptly", elapsed < 2.0, f"{elapsed:.2f}s")
    check("cancel: subagent_start was seen before the close",
          any("subagent_start" in e for e in seen))
    check("cancel: nested loop task cancelled (no leftover tasks)", not leftover, str(leftover))
    msgs = store.get_messages(cid)
    check("cancel: no tool row / no sub-agent rows saved (only the parent's tool_calls row)",
          len(msgs) == 1 and msgs[0]["role"] == "assistant" and msgs[0]["tool_calls"],
          str([(m["role"], (m["content"] or "")[:20]) for m in msgs]))


asyncio.run(main_async())


# ---- 9. /api/chat NDJSON path ----
def make_fake_chat(script):
    calls = {"n": 0, "tools": []}

    async def fake_stream_chat(model, messages, system_prompt="", temperature=0.7, num_ctx=0,
                               tools=None, think=None, max_tokens=0):
        calls["tools"].append([t["function"]["name"] for t in (tools or [])])
        step = script[calls["n"]] if calls["n"] < len(script) else [{"delta": "fallback"}, {"done": True}]
        calls["n"] += 1
        for ev in step:
            yield ev

    return fake_stream_chat, calls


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

client = TestClient(main.app)

# build mode
fake, calls = make_fake_chat([
    call_subagent_step({"task": "list files"}),
    tool_step("ws_ls", {"path": ""}),
    answer_step("sub answer"),
    answer_step("parent answer"),
])
ollama.stream_chat = fake
main.ollama.stream_chat = fake
conv = store.create_conversation(model="stub-model", title="wire-build", code_mode=True)
wire = []
with client.stream("POST", "/api/chat", json={
    "conversation_id": conv["id"], "content": "delegate please", "model": "stub-model",
    "tools": True, "code_mode": True, "think": "off",
}) as resp:
    check("wire build: status 200", resp.status_code == 200)
    for line in resp.iter_lines():
        if line:
            wire.append(json.loads(line))
check("wire build: call_subagent offered to the parent",
      "call_subagent" in calls["tools"][0], str(calls["tools"][0]))
check("wire build: subagent_start / subagent_tool / subagent_done on the wire",
      any("subagent_start" in e for e in wire) and any("subagent_tool" in e for e in wire)
      and any("subagent_done" in e for e in wire))
wire_deltas = [e["delta"] for e in wire if "delta" in e]
check("wire build: only the parent's delta on the wire", wire_deltas == ["parent answer"], str(wire_deltas))
wire_tool = next(e["tool"] for e in wire if "tool" in e)
check("wire build: tool event carries the subagent result",
      wire_tool["name"] == "call_subagent"
      and wire_tool["output"].startswith("[subagent · stub-model · 2 rounds · 1 tool call]"),
      wire_tool["output"].splitlines()[0])

# casual mode
fake, calls = make_fake_chat([
    call_subagent_step({"task": "answer from memory"}),
    answer_step("sub answer"),
    answer_step("parent answer"),
])
ollama.stream_chat = fake
main.ollama.stream_chat = fake
conv = store.create_conversation(model="stub-model", title="wire-casual", code_mode=False)
wire = []
with client.stream("POST", "/api/chat", json={
    "conversation_id": conv["id"], "content": "delegate please", "model": "stub-model",
    "tools": True, "code_mode": False, "think": "off",
}) as resp:
    check("wire casual: status 200", resp.status_code == 200)
    for line in resp.iter_lines():
        if line:
            wire.append(json.loads(line))
check("wire casual: call_subagent offered to the parent",
      "call_subagent" in calls["tools"][0], str(calls["tools"][0]))
check("wire casual: sub-agent offered only the casual read set",
      set(calls["tools"][1]) == CASUAL_READ, str(sorted(calls["tools"][1])))
check("wire casual: subagent events on the wire",
      any("subagent_start" in e for e in wire) and any("subagent_done" in e for e in wire))
check("wire casual: only the parent's delta on the wire",
      [e["delta"] for e in wire if "delta" in e] == ["parent answer"])

# ---- 10. Phase C settings round-trip (/api/settings) ----
r = client.get("/api/settings").json()
check("GET /api/settings exposes subagent_* defaults",
      r.get("subagent_model") == "" and r.get("subagent_think") == "" and r.get("subagent_base_url") == "",
      str({k: r.get(k) for k in ("subagent_model", "subagent_think", "subagent_base_url")}))
resp = client.patch("/api/settings", json={
    "subagent_model": "  qwen3.5:4b  ", "subagent_think": "med", "subagent_base_url": "http://127.0.0.1:1234/v1",
})
check("PATCH subagent_* accepted", resp.status_code == 200, str(resp.status_code))
r = client.get("/api/settings").json()
check("subagent_* round-trip (model stripped, think canonicalized)",
      r["subagent_model"] == "qwen3.5:4b" and r["subagent_think"] == "medium"
      and r["subagent_base_url"] == "http://127.0.0.1:1234/v1",
      str({k: r.get(k) for k in ("subagent_model", "subagent_think", "subagent_base_url")}))
resp = client.patch("/api/settings", json={"subagent_base_url": "ftp://nope"})
check("PATCH rejects a non-http(s) subagent_base_url", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"subagent_think": "bogus"})
check("PATCH rejects an invalid subagent_think", resp.status_code == 422, str(resp.status_code))
client.patch("/api/settings", json={"subagent_model": "x" * 300})
r = client.get("/api/settings").json()
check("subagent_model capped at 200 chars", len(r["subagent_model"]) == 200, str(len(r["subagent_model"])))
client.patch("/api/settings", json={"subagent_model": "", "subagent_think": "off", "subagent_base_url": ""})
r = client.get("/api/settings").json()
check("subagent_* cleared", r["subagent_model"] == "" and r["subagent_think"] == "off" and r["subagent_base_url"] == "",
      str({k: r.get(k) for k in ("subagent_model", "subagent_think", "subagent_base_url")}))

# ---- 11. Phase D: sub-agent profiles ----
r = client.get("/api/settings").json()
check("GET /api/settings exposes subagent_profiles default []",
      r.get("subagent_profiles") == [], str(r.get("subagent_profiles")))
resp = client.patch("/api/settings", json={"subagent_profiles": [{"label": ""}]})
check("PATCH rejects a profile with an empty label", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"subagent_profiles": [{"label": "Cyber"}, {"label": " cyber "}]})
check("PATCH rejects duplicate labels (case-insensitive)", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"subagent_profiles": [{"label": "Cyber", "base_url": "ftp://nope"}]})
check("PATCH rejects a profile with a non-http(s) base_url", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"subagent_profiles": [{"label": "Cyber", "think": "bogus"}]})
check("PATCH rejects a profile with an invalid think", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"subagent_profiles": [{"label": f"P{i}"} for i in range(21)]})
check("PATCH rejects more than 20 profiles", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"subagent_profiles": "nope"})
check("PATCH rejects a non-list subagent_profiles", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"subagent_profiles": [
    {"label": "  Cyber  ", "model": "  cyber-model  ", "base_url": "http://127.0.0.1:60001/v1",
     "think": "med", "description": "  security / CTF / pentest tasks  "},
    {"label": "3D", "model": "", "base_url": "", "think": "", "description": "3D modelling and shaders"},
]})
check("PATCH valid subagent_profiles accepted", resp.status_code == 200, str(resp.status_code))
r = client.get("/api/settings").json()
profs = r.get("subagent_profiles") or []
check("subagent_profiles round-trip (labels stripped, think canonicalized, fields kept)",
      len(profs) == 2
      and profs[0] == {"label": "Cyber", "model": "cyber-model", "base_url": "http://127.0.0.1:60001/v1",
                       "think": "medium", "description": "security / CTF / pentest tasks"}
      and profs[1]["label"] == "3D" and profs[1]["model"] == "" and profs[1]["base_url"] == ""
      and profs[1]["think"] == "" and profs[1]["description"] == "3D modelling and shaders",
      str(profs))
resp = client.patch("/api/settings", json={"subagent_profiles": [{"label": "L" * 80, "description": "d" * 400}]})
r = client.get("/api/settings").json()
p0 = (r.get("subagent_profiles") or [{}])[0]
check("profile label capped at 40 chars, description at 200",
      len(p0.get("label", "")) == 40 and len(p0.get("description", "")) == 200,
      f"label={len(p0.get('label', ''))} desc={len(p0.get('description', ''))}")
# restore profiles for resolution tests (Cyber/3D on the parent engine,
# Remote on its own server)
client.patch("/api/settings", json={"subagent_profiles": [
    {"label": "Cyber", "model": "cyber-model", "base_url": "",
     "think": "medium", "description": "security / CTF / pentest tasks"},
    {"label": "3D", "model": "blender-model", "base_url": "", "think": "", "description": "3D modelling and shaders"},
    {"label": "Remote", "model": "remote-model", "base_url": "http://127.0.0.1:60001/v1",
     "think": "low", "description": "remote server tasks"},
]})
check("resolve_subagent_profile matches label case-insensitively",
      (agent_loop.resolve_subagent_profile({"profile": "  cyber "}) or {}).get("label") == "Cyber")
check("resolve_subagent_profile returns None when no profile arg",
      agent_loop.resolve_subagent_profile({}) is None)
try:
    agent_loop.resolve_subagent_profile({"profile": "Nope"})
    unknown_ok = False
except ValueError as exc:
    unknown_ok = "available: Cyber, 3D, Remote" in str(exc)
check("resolve_subagent_profile raises on an unknown label listing available labels", unknown_ok)
# tool description enumeration (request-time copy; TOOLS itself untouched)
static_desc = next(t for t in main.TOOLS if t["function"]["name"] == "call_subagent")["function"]["description"]
enriched = agent_loop.inject_subagent_profiles(main.TOOLS)
enriched_desc = next(t for t in enriched if t["function"]["name"] == "call_subagent")["function"]["description"]
check("inject_subagent_profiles enumerates label + description + model + server",
      "Cyber" in enriched_desc and "security / CTF / pentest tasks" in enriched_desc
      and "cyber-model" in enriched_desc and "http://127.0.0.1:60001/v1" in enriched_desc
      and "3D" in enriched_desc and "3D modelling and shaders" in enriched_desc,
      enriched_desc[-260:])
check("inject_subagent_profiles does not mutate the static TOOLS description",
      "Configured sub-agent profiles" not in static_desc
      and next(t for t in main.TOOLS if t["function"]["name"] == "call_subagent")["function"]["description"] == static_desc)
check("subagent_profiles_text lists both profiles",
      "Cyber" in agent_loop.subagent_profiles_text() and "3D" in agent_loop.subagent_profiles_text())
async def phase_d_async():
    # resolution: per-call profile > per-call model > profile model > setting > parent
    tools, out, eng = await sub_tools_for({"task": "t", "profile": "Cyber"}, code_mode=True)
    check("profile model used when no per-call model",
          eng.calls[0]["model"] == "cyber-model", eng.calls[0]["model"])
    check("profile think used (medium -> 'medium')", eng.calls[0]["think"] == "medium", str(eng.calls[0]["think"]))
    check("result header shows the profile label + model",
          out.result_text.startswith("[subagent · Cyber · cyber-model · "), out.result_text.splitlines()[0])
    tools, out, eng = await sub_tools_for({"task": "t", "profile": "Cyber", "model": "call-model"}, code_mode=True)
    check("per-call model overrides the profile model",
          eng.calls[0]["model"] == "call-model", eng.calls[0]["model"])
    check("header still shows the profile label with a per-call model",
          out.result_text.startswith("[subagent · Cyber · call-model · "), out.result_text.splitlines()[0])
    tools, out, eng = await sub_tools_for({"task": "t", "profile": "Cyber", "think": False}, code_mode=True)
    check("per-call think overrides the profile think", eng.calls[0]["think"] is False, str(eng.calls[0]["think"]))
    store.set_setting("subagent_model", "setting-model")
    tools, out, eng = await sub_tools_for({"task": "t", "profile": "3D"}, code_mode=True)
    check("profile model beats the subagent_model setting",
          eng.calls[0]["model"] == "blender-model", eng.calls[0]["model"])
    client.patch("/api/settings", json={"subagent_profiles": [
        {"label": "Cyber", "model": "cyber-model", "base_url": "",
         "think": "medium", "description": "security / CTF / pentest tasks"},
        {"label": "Bare", "model": "", "base_url": "", "think": "", "description": ""},
    ]})
    tools, out, eng = await sub_tools_for({"task": "t", "profile": "Bare"}, code_mode=True)
    check("profile with empty model falls back to the subagent_model setting",
          eng.calls[0]["model"] == "setting-model", eng.calls[0]["model"])
    store.set_setting("subagent_model", "")
    store.set_setting("subagent_think", "high")
    tools, out, eng = await sub_tools_for({"task": "t", "profile": "Bare"}, code_mode=True)
    check("profile with empty think falls back to the subagent_think setting",
          eng.calls[0]["think"] == "high", str(eng.calls[0]["think"]))
    store.set_setting("subagent_think", "")
    tools, out, eng = await sub_tools_for({"task": "t", "profile": "Nope"}, code_mode=True)
    check("unknown profile label is refused with the available labels, no sub-agent call",
          "no sub-agent profile named 'Nope'" in out.result_text and "available: Cyber, Bare" in out.result_text
          and not eng.calls, out.result_text[:120])
    # profile base_url routes to its own engine (monkeypatch get_engine)
    store.set_setting("compat_api_key", "sk-profile-key")
    captured = {}
    real_get_engine = agent_loop.engine_registry.get_engine
    profile_engine = ScriptEngine([answer_step("cyber answer")])
    def fake_get_engine2(provider=None, base_url=None, api_key=None):
        captured.update(provider=provider, base_url=base_url, api_key=api_key)
        return profile_engine
    agent_loop.engine_registry.get_engine = fake_get_engine2
    try:
        cid = new_conv("profile-route")
        client.patch("/api/settings", json={"subagent_profiles": [
            {"label": "Remote", "model": "remote-model", "base_url": "http://127.0.0.1:60001/v1",
             "think": "low", "description": "remote server tasks"},
        ]})
        parent_engine = ScriptEngine([call_subagent_step({"task": "audit this", "profile": "Remote"}), answer_step("parent done")])
        ctx = make_ctx(cid, engine=parent_engine, code_mode=True)
        working = [{"role": "user", "content": "parent question"}]
        events = []
        async for ev in agent_loop.run_tool_loop(ctx, working):
            events.append(ev)
        check("profile base_url routes the sub-agent to its own OpenAICompat engine",
              len(profile_engine.calls) == 1 and len(parent_engine.calls) == 2
              and profile_engine.calls[0]["model"] == "remote-model"
              and profile_engine.calls[0]["think"] == "low",
              f"profile={len(profile_engine.calls)} parent={len(parent_engine.calls)}")
        check("get_engine called with the profile base_url + compat_api_key",
              captured == {"provider": "openai_compat", "base_url": "http://127.0.0.1:60001/v1", "api_key": "sk-profile-key"},
              str(captured))
        start_ev = next(e["subagent_start"] for e in events if "subagent_start" in e)
        check("subagent_start event carries the profile label",
              start_ev.get("profile") == "Remote" and start_ev.get("model") == "remote-model", str(start_ev))
        tool_ev = next(e["tool"] for e in events if "tool" in e)
        check("result header shows the profile label on the routed run",
              tool_ev["output"].startswith("[subagent · Remote · remote-model · 1 round · 0 tool calls]"),
              tool_ev["output"].splitlines()[0])
    finally:
        agent_loop.engine_registry.get_engine = real_get_engine
        store.set_setting("compat_api_key", "")

asyncio.run(phase_d_async())

# /api/chat wire: the orchestrator's call_subagent description carries the profiles
client.patch("/api/settings", json={"subagent_profiles": [
    {"label": "Cyber", "model": "cyber-model", "base_url": "", "think": "medium",
     "description": "security / CTF / pentest tasks"},
    {"label": "Bare", "model": "", "base_url": "", "think": "", "description": ""},
]})
fake, calls = make_fake_chat([answer_step("parent answer")])
ollama.stream_chat = fake
main.ollama.stream_chat = fake
seen_descs = []
async def fake_stream_chat_capture(model, messages, system_prompt="", temperature=0.7, num_ctx=0,
                                   tools=None, think=None, max_tokens=0):
    seen_descs.append({t["function"]["name"]: t["function"].get("description", "") for t in (tools or [])})
    yield {"delta": "parent answer"}
    yield {"done": True, "eval_count": 2}
ollama.stream_chat = fake_stream_chat_capture
main.ollama.stream_chat = fake_stream_chat_capture
conv = store.create_conversation(model="stub-model", title="wire-profiles", code_mode=True)
with client.stream("POST", "/api/chat", json={
    "conversation_id": conv["id"], "content": "hi", "model": "stub-model",
    "tools": True, "code_mode": True, "think": "off",
}) as resp:
    for _ in resp.iter_lines():
        pass
desc = (seen_descs[0].get("call_subagent") if seen_descs else "") or ""
check("wire: call_subagent description sent to the model enumerates the profiles",
      "Cyber" in desc and "security / CTF / pentest tasks" in desc and "Bare" in desc,
      desc[-160:])
client.patch("/api/settings", json={"subagent_profiles": []})
r = client.get("/api/settings").json()
check("subagent_profiles cleared", r.get("subagent_profiles") == [], str(r.get("subagent_profiles")))

# ---- 12. empty-label draft filter (SettingsModal validSubProfiles) ----
# The backend requires a label on every profile; a freshly added row is a
# label-less draft until the user types one, so the frontend must filter those
# drafts out of every subagentProfiles commit (was: 422 + "save failed").
resp = client.patch("/api/settings", json={"subagent_profiles": [
    {"label": "Cyber", "model": "cyber-model", "base_url": "", "think": "", "description": ""},
    {"label": "", "model": "", "base_url": "", "think": "", "description": ""},
]})
check("PATCH rejects a label-less draft mixed with a valid profile (422)",
      resp.status_code == 422, str(resp.status_code))
r = client.get("/api/settings").json()
check("rejected draft PATCH leaves the stored profiles unchanged",
      r.get("subagent_profiles") == [], str(r.get("subagent_profiles")))
resp = client.patch("/api/settings", json={"subagent_profiles": [{"label": "   "}]})
check("PATCH rejects a whitespace-only label draft (422)", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"subagent_profiles": [{"model": "m"}]})
check("PATCH rejects a draft with no label key (422)", resp.status_code == 422, str(resp.status_code))
resp = client.patch("/api/settings", json={"subagent_profiles": [
    {"label": "Cyber", "model": "cyber-model", "base_url": "", "think": "", "description": ""},
]})
r = client.get("/api/settings").json()
check("PATCH accepts the filtered list (valid profiles only)",
      resp.status_code == 200 and [p.get("label") for p in r.get("subagent_profiles") or []] == ["Cyber"],
      f"{resp.status_code} {r.get('subagent_profiles')}")
client.patch("/api/settings", json={"subagent_profiles": []})

ROOT = Path(__file__).resolve().parents[2]
src = (ROOT / "frontend" / "src" / "components" / "SettingsModal.jsx").read_text(encoding="utf-8")
check("SettingsModal.jsx: validSubProfiles filters label-less drafts",
      re.search(r"function validSubProfiles\(list\)\s*\{\s*return \(list \|\| \[\]\)\.filter\(\(p\) => \(p\.label \|\| ''\)\.trim\(\)\)", src) is not None)
src_sites = len(re.findall(r"subagentProfiles: validSubProfiles\(", src))
src_commit_sites = len(re.findall(r"commitNow\(\{ subagentProfiles: validSubProfiles\(", src))
check("SettingsModal.jsx: all 4 subagentProfiles commits go through validSubProfiles",
      src_sites == 4 and src_commit_sites == 3, f"{src_sites} sites / {src_commit_sites} commitNow")

dist_files = sorted((ROOT / "frontend" / "dist" / "assets").glob("index-*.js"))
bundle = dist_files[-1].read_text(encoding="utf-8") if dist_files else ""
m = re.search(r'function ([A-Za-z_$][\w$]*)\((\w+)\)\{return\(\2\|\|\[\]\)\.filter\((\w+)=>\(\3\.label\|\|""\)\.trim\(\)\)\}', bundle)
check("built bundle: contains the validSubProfiles draft filter", m is not None,
      dist_files[-1].name if dist_files else "no built bundle")
if m:
    ident = m.group(1)
    sites = len(re.findall(r"subagentProfiles:" + re.escape(ident) + r"\(", bundle))
    check("built bundle: all 4 subagentProfiles commits use the filter", sites == 4, str(sites))
    node = shutil.which("node")
    if node:
        js = m.group(0) + """
const f = %s;
const cases = [
  [[{label:""},{label:"Cyber"}], ["Cyber"]],
  [[{label:"   "},{label:"3D"}], ["3D"]],
  [[{label:"Cyber"},{label:"3D"}], ["Cyber","3D"]],
  [[{label:""}], []],
  [null, []],
  [[], []],
];
let ok = true;
for (const [input, want] of cases) {
  const got = f(input).map(p => p.label);
  if (JSON.stringify(got) !== JSON.stringify(want)) { ok = false; console.log("MISMATCH", JSON.stringify(input), JSON.stringify(got)); }
}
console.log(ok ? "OK" : "BAD");
""" % ident
        proc = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=30)
        check("built filter (node eval): drops label-less/whitespace drafts, keeps valid rows",
              proc.returncode == 0 and proc.stdout.strip() == "OK", (proc.stdout + proc.stderr).strip()[:120])
    else:
        print("SKIP  built filter node eval (node not on PATH)")

print("\n" + ("ALL CHECKS PASSED" if not fails else f"FAILURES: {fails}"))
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if fails else 0)
