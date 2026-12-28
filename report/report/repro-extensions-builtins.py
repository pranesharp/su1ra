"""Extensions manager Phase 0 — built-in tool registry + disabled_tools harness.

Covers:
  1. Registry integrity: every TOOLS entry has a registry row; tiers match
     EVERYWHERE_TOOLS; safety rails exist with can_disable=False; every tool
     row is disableable; the registry is the single source of the tier table.
  2. /api/settings round-trip: disabled_tools defaults to [], PATCH persists,
     GET returns it; unknown ids, safety rails and non-lists are 422.
  3. Chat filter: a disabled tool is NOT offered to the model (casual and
     build), and the prompt guidance (casual guidance block + build directive)
     no longer names it — while the remaining tools stay named.
  4. Tier gate refuses a disabled tool the model calls anyway (no execution),
     with a "disabled" message distinct from the casual/build-mode refusal.
  5. /api/extensions/builtins exposes the registry with disabled flags.

Run:  XDG_DATA_HOME=$(mktemp -d) APPDATA=$(mktemp -d) .venv/Scripts/python.exe report/report/repro-extensions-builtins.py
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="su1ra-ext-builtins-")
os.environ["XDG_DATA_HOME"] = TMP
os.environ["APPDATA"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

import store  # noqa: E402
store.init_db()

import tool_registry  # noqa: E402
import main  # noqa: E402
import ollama  # noqa: E402
import websearch  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL "), name, extra)
    if not cond:
        fails.append(name)


client = TestClient(main.app)

# ---- 1. registry integrity ----
tool_names = [t["function"]["name"] for t in main.TOOLS]
reg_ids = [e["id"] for e in tool_registry.TOOL_REGISTRY if e["kind"] == "tool"]
check("registry covers every TOOLS entry", sorted(reg_ids) == sorted(tool_names),
      f"tools={len(tool_names)} registry={len(reg_ids)}")
check("registry has no extra tool ids", set(reg_ids) == set(tool_names))
everywhere_reg = {e["id"] for e in tool_registry.TOOL_REGISTRY
                  if e["kind"] == "tool" and e["tier"] == "everywhere"}
everywhere_main = {t["function"]["name"] for t in main.EVERYWHERE_TOOLS}
check("registry tier table == EVERYWHERE_TOOLS", everywhere_reg == everywhere_main,
      str(sorted(everywhere_reg ^ everywhere_main)))
check("everywhere tools are casual+build, build tools are build-only",
      all(e["modes"] == (["casual", "build"] if e["tier"] == "everywhere" else ["build"])
          for e in tool_registry.TOOL_REGISTRY if e["kind"] == "tool"))
check("every tool row is disableable", all(e["can_disable"] for e in tool_registry.TOOL_REGISTRY
                                           if e["kind"] == "tool"))
rails = {e["id"] for e in tool_registry.TOOL_REGISTRY if e["kind"] == "rail"}
check("safety rails present", rails == {"workspace_boundary", "no_delete_rule", "tier_gate",
                                        "ssrf_guard", "sandbox_default"}, str(sorted(rails)))
check("rails are NOT disableable", all(not e["can_disable"] for e in tool_registry.TOOL_REGISTRY
                                       if e["kind"] == "rail"))
check("rails are not tools", not (rails & set(tool_names)))
check("every row has a description", all(e.get("description") for e in tool_registry.TOOL_REGISTRY))
check("default disabled set is empty", tool_registry.disabled_list() == [])

# ---- 2. /api/settings round-trip + validation ----
r = client.get("/api/settings")
check("GET /api/settings has disabled_tools []", r.status_code == 200 and r.json().get("disabled_tools") == [])

r = client.patch("/api/settings", json={"disabled_tools": ["web_search", "get_datetime"]})
check("PATCH disabled_tools accepted", r.status_code == 200, r.text[:120])
got = client.get("/api/settings").json().get("disabled_tools")
check("disabled_tools round-trips through GET", got == ["get_datetime", "web_search"], str(got))

r = client.patch("/api/settings", json={"disabled_tools": ["no_such_tool"]})
check("PATCH unknown tool -> 422", r.status_code == 422, r.text[:120])
r = client.patch("/api/settings", json={"disabled_tools": ["workspace_boundary"]})
check("PATCH safety rail -> 422", r.status_code == 422, r.text[:120])
r = client.patch("/api/settings", json={"disabled_tools": "web_search"})
check("PATCH non-list -> 422", r.status_code == 422, r.text[:120])
check("rejected PATCHes left the setting untouched",
      client.get("/api/settings").json().get("disabled_tools") == ["get_datetime", "web_search"])

r = client.patch("/api/settings", json={"disabled_tools": []})
check("PATCH [] clears disabled_tools", r.status_code == 200
      and client.get("/api/settings").json().get("disabled_tools") == [])

# ---- 3. chat filter + prompt guidance ----
captured = {}
plan = {"call": None}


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
    if plan["call"] and not any(m.get("role") == "tool" for m in messages):
        name, args = plan["call"]
        yield {"tool_calls": [{"function": {"name": name, "arguments": args}}]}
        yield {"done": True, "eval_count": 3}
    else:
        yield {"delta": "ok"}
        yield {"done": True, "eval_count": 1}


ollama.stream_chat = fake_stream_chat
ollama.model_supports_tools = fake_supports_tools
ollama.model_supports_vision = fake_supports_vision
ollama.model_supports_think = fake_supports_think
ollama.model_context_length = fake_ctx
main.ollama.stream_chat = fake_stream_chat

casual = client.post("/api/conversations", json={"model": "m", "code_mode": False}).json()
build = client.post("/api/conversations", json={"model": "m", "code_mode": True}).json()


def chat(conv_id, code_mode, text="hi", call=None):
    captured.clear()
    plan["call"] = call
    r = client.post("/api/chat", json={
        "conversation_id": conv_id, "content": text, "model": "m",
        "tools": True, "code_mode": code_mode, "think": "off",
    })
    assert r.status_code == 200, r.text
    events = [json.loads(l) for l in r.text.splitlines() if l.strip()]
    return events


# default: nothing disabled -> full tiers, same as before
chat(casual["id"], False)
check("casual default offers the everywhere tier",
      set(captured["tools"]) == everywhere_main, str(captured["tools"]))
check("casual default guidance names web_search", "web_search" in captured["system"])
chat(build["id"], True)
check("build default offers every tool", set(captured["tools"]) == set(tool_names))
check("build default directive has FILE-FIRST + REFERENCE DISCIPLINE + build_pptx",
      "FILE-FIRST DELIVERY" in captured["system"] and "REFERENCE DISCIPLINE" in captured["system"]
      and "build_pptx" in captured["system"])

# casual: disable web_search + get_datetime
client.patch("/api/settings", json={"disabled_tools": ["web_search", "get_datetime"]})
chat(casual["id"], False)
check("casual: disabled tools NOT offered",
      "web_search" not in captured["tools"] and "get_datetime" not in captured["tools"],
      str(captured["tools"]))
check("casual: other everywhere tools still offered",
      {"run_python", "run_shell", "read_document", "fetch_url"} <= set(captured["tools"]))
check("casual: guidance no longer mentions web_search or get_datetime",
      "web_search" not in captured["system"] and "get_datetime" not in captured["system"])
check("casual: guidance still mentions the armed tools",
      "run_python" in captured["system"] and "fetch_url" in captured["system"]
      and "read_document" in captured["system"])
check("casual: guidance drops the web_search-FIRST line",
      "call web_search FIRST" not in captured["system"])
check("casual: CONTEXT_NOTE_RULE still rides along",
      "system-injected metadata" in captured["system"])

# casual: disable fetch_url only -> web_search still named, fetch_url not
client.patch("/api/settings", json={"disabled_tools": ["fetch_url"]})
chat(casual["id"], False)
check("casual: fetch_url disabled -> not offered, not named",
      "fetch_url" not in captured["tools"] and "fetch_url" not in captured["system"])
check("casual: web_search still offered + named", "web_search" in captured["tools"]
      and "web_search" in captured["system"])

# build: disable build_pptx + ws_write
client.patch("/api/settings", json={"disabled_tools": ["build_pptx", "ws_write"]})
chat(build["id"], True)
check("build: disabled tools NOT offered",
      "build_pptx" not in captured["tools"] and "ws_write" not in captured["tools"],
      str(captured["tools"]))
check("build: directive no longer mentions build_pptx or ws_write",
      "build_pptx" not in captured["system"] and "ws_write" not in captured["system"])
check("build: FILE-FIRST rule dropped with ws_write",
      "FILE-FIRST DELIVERY" not in captured["system"])
check("build: remaining builders + ws tools still named",
      "build_xlsx" in captured["system"] and "build_docx" in captured["system"]
      and "ws_read" in captured["system"] and "ws_edit" in captured["system"])

# build: disable request_resources -> REFERENCE DISCIPLINE gone, rest intact
client.patch("/api/settings", json={"disabled_tools": ["request_resources"]})
chat(build["id"], True)
check("build: request_resources disabled -> not offered",
      "request_resources" not in captured["tools"])
check("build: REFERENCE DISCIPLINE dropped with request_resources",
      "REFERENCE DISCIPLINE" not in captured["system"]
      and "request_resources" not in captured["system"])
check("build: FILE-FIRST still present when ws_write armed",
      "FILE-FIRST DELIVERY" in captured["system"])

# build: disable get_datetime -> clock tail no longer suggests it
client.patch("/api/settings", json={"disabled_tools": ["get_datetime"]})
chat(build["id"], True)
tail = captured["messages"][-1]["content"] if captured["messages"] else ""
check("build: clock tail no longer names get_datetime",
      "get_datetime" not in tail and "current date/time" in tail, tail[:120])

# ---- 4. tier gate refuses a disabled tool (no execution) ----
calls = {"search": 0}


async def spy_search(query):
    calls["search"] += 1
    return {"ok": True, "results": [], "backend": "spy"}


websearch.search = spy_search
main.websearch.search = spy_search

client.patch("/api/settings", json={"disabled_tools": ["web_search"]})
events = chat(casual["id"], False, "search the web", call=("web_search", {"query": "latest news"}))
tool_evts = [e["tool"] for e in events if "tool" in e]
check("gate: disabled web_search call produced a tool event", len(tool_evts) == 1, str(len(tool_evts)))
out = tool_evts[0]["output"] if tool_evts else ""
check("gate: refusal says the tool is disabled", "disabled" in out.lower(), out[:120])
check("gate: disabled tool was NOT executed", calls["search"] == 0, f"calls={calls['search']}")

# build: disabled builder refused, not run
client.patch("/api/settings", json={"disabled_tools": ["build_pptx"]})
events = chat(build["id"], True, "make a deck",
              call=("build_pptx", {"filename": "x.pptx", "slides": [{"layout": "title", "title": "T"}]}))
tool_evts = [e["tool"] for e in events if "tool" in e]
out = tool_evts[0]["output"] if tool_evts else ""
check("gate: disabled build_pptx refused in build mode", "disabled" in out.lower(), out[:120])
check("gate: build_pptx did not report a deck", "pptx ok" not in out)

# tier gate still refuses build-only tools in casual (unchanged)
client.patch("/api/settings", json={"disabled_tools": []})
casual2 = client.post("/api/conversations", json={"model": "m", "code_mode": False}).json()
events = chat(casual2["id"], False, "write a file", call=("ws_write", {"path": "x.txt", "content": "x"}))
tool_evts = [e["tool"] for e in events if "tool" in e]
out = tool_evts[0]["output"] if tool_evts else ""
check("gate: ws_write in casual still refused as mode-only",
      "not available in this mode" in out and "build mode" in out, out[:120])

# ---- 5. /api/extensions/builtins ----
client.patch("/api/settings", json={"disabled_tools": ["web_search"]})
r = client.get("/api/extensions/builtins")
data = r.json()
by_id = {b["id"]: b for b in data.get("builtins", [])}
check("builtins endpoint lists every registry row",
      r.status_code == 200 and len(by_id) == len(tool_registry.TOOL_REGISTRY))
check("builtins endpoint flags the disabled tool",
      by_id.get("web_search", {}).get("disabled") is True
      and by_id.get("run_python", {}).get("disabled") is False)
check("builtins endpoint keeps rails locked",
      by_id.get("workspace_boundary", {}).get("can_disable") is False
      and by_id.get("workspace_boundary", {}).get("kind") == "rail")

client.patch("/api/settings", json={"disabled_tools": []})
print("\n" + ("ALL CHECKS PASSED" if not fails else f"FAILURES: {fails}"))
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if fails else 0)
