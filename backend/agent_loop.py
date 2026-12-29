"""Tool dispatch + the tool round loop, extracted from the /api/chat handler.

The chat handler still owns the request: it builds the prompt/history, streams
the response and serializes events. This module owns the two pieces a
sub-agent tool will reuse verbatim:

  execute_tool(name, arguments, ctx) -> ToolOutcome
      the tier gate + the if/elif dispatch chain for ONE tool call (no
      events, no DB writes — the loop owns those).
  run_tool_loop(ctx, working) -> async generator of event dicts
      the round loop: stream_chat per round, tool-call accumulation, the
      content-call heal, the empty-answer nudge, the budget note, dispatch,
      the assistant/tool DB writes and the NDJSON event dicts.

The loop yields the same dicts the chat handler used to json.dumps inline
(stream chunks, {"tool_start": ...}, {"tool": ...}, {"done": ...}), so the
parent handler is `async for ev in run_tool_loop(...): yield json.dumps(ev) +
"\n"` and its wire output is byte-identical.
"""
import asyncio
import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

import context_summary
import diffusion
import doc_builders
import ollama
import pptx_builder
import runner
import store
import tool_registry
import vram
import websearch
import workspace
from engines import registry as engine_registry

MAX_TOOL_ROUNDS = 3
MAX_RESULT_CHARS = 12000
MAX_RESOURCE_ITEMS = 10
# Raw fetch cap per cart item: raw text is the default because summarization
# strips the exact signatures/types/patterns that fix hallucinations; long
# pages are fine because read_document paginates.
RAW_FETCH_CHARS = 150_000
# Summarize mode feeds at most this much page text to the one-shot model call.
SUMMARIZE_INPUT_CHARS = 60_000
# Documents whose extracted text is at or below this are inlined into the
# message; longer ones are stored and fetched on demand via read_document.
INLINE_DOC_CHARS = 8000


def format_ws_result(res):
    """One-line-ish human text for a workspace tool result dict."""
    if not res.get("ok"):
        return f"[denied/error: {res.get('error')}]"
    if "entries" in res:
        if not res["entries"]:
            return f"[{res['path'] or '.'}/ — empty]"
        lines = [f"[{(d['name'] + '/') if d['dir'] else d['name']}" + ("" if d["dir"] else f" ({d['size']}b)") + "]" for d in res["entries"]]
        return f"[{res['path'] or '.'}/]\n" + "\n".join(lines)
    if "content" in res:
        note = f" ({res['chars']} chars total, truncated)" if res.get("truncated") else f" ({res['chars']} chars)"
        return f"[{res['path']}{note}]\n{res['content']}"
    if "replaced" in res:
        return f"[edited {res['path']}: 1 anchor replaced]"
    if "exists" in res:
        return f"[folder {res['path']}" + (" — already existed]" if res["exists"] else " — created]")
    return f"[{res.get('path', 'ok')}: {res.get('chars', 0)} chars written]"


def format_pptx_result(res):
    """Human text for a build_pptx tool result."""
    if not res.get("ok"):
        return f"[pptx error: {res.get('error')}]"
    lines = [f"[pptx ok] {res['path']} · {res['slides']} slide(s) · theme {res['theme']} · preview: {res['preview']}"]
    lines += [f"[warn] {w}" for w in res.get("warnings", [])]
    return "\n".join(lines)


def format_doc_result(res, label):
    """Human text for a build_xlsx/docx/pdf tool result."""
    if not res.get("ok"):
        return f"[{label} error: {res.get('error')}]"
    summary = (
        f"{res['sheets']} sheet(s)" if "sheets" in res else f"{res['blocks']} block(s)"
    )
    lines = [f"[{label} ok] {res['path']} · {summary} · preview: {res['preview']}"]
    lines += [f"[warn] {w}" for w in res.get("warnings", [])]
    return "\n".join(lines)


def read_document_slice(conversation_id, arguments):
    """Return a slice of a stored document's text, addressed by its [doc N] label."""
    try:
        doc_num = int(arguments.get("doc"))
    except (TypeError, ValueError):
        return "[read_document: 'doc' must be the number from the [doc N] label]"
    offset = arguments.get("offset") or 0
    limit = arguments.get("limit") or INLINE_DOC_CHARS
    try:
        offset = max(0, int(offset))
        limit = max(1, min(int(limit), 20000))
    except (TypeError, ValueError):
        return "[read_document: offset/limit must be integers]"
    docs = [
        a for a in store.get_attachments_for_conversation(conversation_id)
        if a.get("kind") == "document"
    ]
    if doc_num < 1 or doc_num > len(docs):
        return f"[read_document: no document [doc {doc_num}] in this chat — available: 1..{len(docs)}]"
    ref = store.get_attachment(docs[doc_num - 1]["id"])
    text = (ref or {}).get("text") or ""
    if not text:
        return f"[read_document: [doc {doc_num}] has no extractable text]"
    chunk = text[offset:offset + limit]
    end = offset + len(chunk)
    header = f"[doc {doc_num} · {ref['filename']} · chars {offset}-{end} of {len(text)}]"
    if end < len(text):
        header += f"\n(more remains — call read_document again with offset={end})"
    return f"{header}\n{chunk}"


def clean_resource_items(raw):
    """Normalize request_resources args — normalize-don't-reject: a single
    dict or bare string is accepted as a one-item list, junk is dropped,
    strings are trimmed, count clamped to 10. Raises ValueError with a
    teaching message when nothing usable remains."""
    if isinstance(raw, (str, dict)):
        raw = [raw]
    if not isinstance(raw, list):
        raise ValueError("pass 'items': 1-10 entries, each with a 'topic' (and ideally a 'why')")
    items = []
    for entry in raw[: MAX_RESOURCE_ITEMS * 5]:
        if isinstance(entry, str):
            entry = {"topic": entry}
        if not isinstance(entry, dict):
            continue
        topic = str(entry.get("topic") or "").strip()
        if not topic:
            continue
        item = {"topic": topic[:300], "why": str(entry.get("why") or "").strip()[:500]}
        hint = str(entry.get("search_hint") or "").strip()
        if hint:
            item["search_hint"] = hint[:300]
        items.append(item)
        if len(items) >= MAX_RESOURCE_ITEMS:
            break
    if not items:
        raise ValueError("need 1-10 items, each with a 'topic' the user can search for (plus a short 'why')")
    return items


def format_resource_request(items):
    """Human/tool-result text for a stored resource request: echo the topics
    back and teach the stop-and-wait contract."""
    lines = ["[resource request sent to the user]"]
    for i, it in enumerate(items, 1):
        line = f"{i}. {it['topic']}"
        if it.get("why"):
            line += f" — {it['why']}"
        if it.get("search_hint"):
            line += f" (search hint: {it['search_hint']})"
        lines.append(line)
    lines.append(
        "STOP generating now and wait — do not write code or call more tools. "
        "The user will reply with the resources attached as [doc N] documents (or a "
        "decline); then consult them with read_document before continuing."
    )
    return "\n".join(lines)


def accumulate_tool_calls(acc, incoming):
    for tc in incoming:
        fn = tc.get("function") or {}
        name = fn.get("name") or ""
        args = fn.get("arguments")
        if (
            acc
            and acc[-1]["name"] == name
            and isinstance(args, str)
            and isinstance(acc[-1]["args"], str)
        ):
            acc[-1]["args"] += args
        else:
            acc.append({"name": name, "args": args if isinstance(args, (str, dict)) else {}})
    return acc


def finalize_tool_call(entry):
    args = entry["args"]
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except json.JSONDecodeError:
            args = {"code": args}
    if not isinstance(args, dict):
        args = {}
    return {"function": {"name": entry["name"], "arguments": args}}


# Literal special tokens models leak into content when they break their own
# tool-call template (observed: Qwen3.8 emitting "<|tool_call|>call:read_document[doc:1]").
_SPECIAL_TOKEN_RE = re.compile(r"<\|/?tool_(?:call|response)\|?>|</?tool_call>", re.I)


def _coerce_scalar(v):
    v = v.strip().strip('"\'')
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    try:
        return int(v)
    except ValueError:
        pass
    try:
        return float(v)
    except ValueError:
        pass
    return v


def _kv_args(inner):
    """'doc:1, offset:0' / 'doc=1' -> {'doc': 1, 'offset': 0} (best effort)."""
    args = {}
    for part in re.split(r"[,;\n]+", inner):
        if ":" in part:
            k, _, v = part.partition(":")
        elif "=" in part:
            k, _, v = part.partition("=")
        else:
            continue
        k = k.strip().strip('"\'')
        if k and k not in args:
            args[k] = _coerce_scalar(v)
    return args


def detect_content_tool_call(text, tool_names):
    body = text.strip()
    if "<tool_call>" in body:
        body = body.replace("<tool_call>", "").replace("<" + "/tool_call>", "").strip()
    if _SPECIAL_TOKEN_RE.search(body):
        body = _SPECIAL_TOKEN_RE.sub(" ", body).strip()
    if body.startswith("```"):
        lines = body.splitlines()
        if len(lines) >= 2:
            body = "\n".join(lines[1:-1]).strip()
    if not body.startswith("{"):
        # Healed shapes: "call:NAME[k:v,...]", 'NAME({...})', 'NAME[k:v]' —
        # the model's tool call leaked as plain text (possibly mid-prose,
        # after a </think>, or with trailing junk). Run the tool instead of
        # rendering the garbage as a final answer (which deadlocks: the model
        # waits for a tool response that never comes).
        body = re.sub(r"</?think>", " ", body, flags=re.I)
        matches = list(re.finditer(
            r"(?:call\s*[:=]\s*)?([a-z_][a-z0-9_]*)\s*(?:\(|\[|\{)(.+?)(?:\)|\]|\})",
            body,
            re.I | re.S,
        ))
        for m in reversed(matches):
            if m.group(1).lower() not in tool_names:
                continue
            inner = m.group(2)
            args = None
            m2 = re.search(r"\{.*\}", inner, re.S)
            if m2:
                try:
                    args = json.loads(m2.group(0))
                except json.JSONDecodeError:
                    args = None
            if not isinstance(args, dict):
                args = _kv_args(inner)
            if args:
                return {"name": m.group(1), "args": args}
        return None
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    if isinstance(parsed.get("function"), dict):
        name = parsed["function"].get("name")
        raw_args = parsed["function"].get("arguments")
    else:
        name = parsed.get("name")
        raw_args = parsed.get("arguments")
    if name not in tool_names:
        return None
    return {"name": name, "args": raw_args}


def tool_result_text(result):
    out = result["output"]
    if len(out) > MAX_RESULT_CHARS:
        out = out[:4000] + "\n...[output truncated]...\n" + out[-8000:]
    if result["timed_out"]:
        status = "killed: 30s timeout"
    elif result["capped"]:
        status = f"exit {result['exit']} — output truncated, process killed"
    else:
        status = f"exit {result['exit']}"
    if result.get("sandbox") == "unavailable":
        reason = result.get("sandbox_reason")
        status += " — sandbox: unavailable, ran unsandboxed"
        if reason:
            status += f" ({reason})"
    if not out.strip():
        return f"[no output — {status}]"
    return f"{out}\n[{status}]"


@dataclass
class ToolContext:
    """Per-request values the loop and dispatch need (store, workspace,
    runner, websearch, builders and tool_registry are module-level imports —
    the same singletons the chat handler used)."""
    conversation_id: int
    model: str
    engine: Any
    sys_prompt: str
    temperature: Any
    context_length: Any
    think: Any
    tools: Optional[list]
    armed: set
    tool_names: frozenset
    code_mode: bool = False
    # Sub-agent support (Phase B): persist=False skips every DB write (the
    # sub-agent transcript never enters the conversation), max_rounds is the
    # loop's tool-round cap (parent default MAX_TOOL_ROUNDS), depth guards
    # against recursion (a sub-agent's armed set has no call_subagent).
    persist: bool = True
    max_rounds: int = MAX_TOOL_ROUNDS
    depth: int = 0
    # Mid-tool event channel: execute_tool emits no events, so a long tool
    # (generate_image) appends {"image_start": ...} / {"image_done": ...} here
    # and run_tool_loop drains + yields them while the call is still running.
    events: list = field(default_factory=list)


@dataclass
class ToolOutcome:
    """One tool call's result: `result` is the runner/workspace dict (or
    None), `result_text` is what the model sees and the DB stores, `ws_path`
    is the path the frontend event carries (builders report their preview
    html; ws_cd/ws_mkdir clear it), `code` is the run_python code echo."""
    result: Optional[dict]
    result_text: str
    ws_path: str = ""
    code: str = ""


# ---- call_subagent (Phase B): a nested agent loop on the parent model ----
# The sub-agent gets a FRESH working list (it never sees the parent chat),
# the parent's model, a restricted tool subset, its own round cap and its own
# timeout. Its transcript is never written to the conversation DB — the
# parent only receives the final answer + a compact trace as a tool result.
SUBAGENT_DEFAULT_ROUNDS = 3
SUBAGENT_MAX_ROUNDS = 5
SUBAGENT_DEFAULT_TIMEOUT = 120
SUBAGENT_MAX_TIMEOUT = 300
SUBAGENT_MIN_TIMEOUT = 1
SUBAGENT_MAX_OUTPUT_CHARS = 8000
SUBAGENT_MAX_TRACE_CHARS = 1200
SUBAGENT_MAX_TASK_CHARS = 8000
SUBAGENT_MAX_CONTEXT_CHARS = 8000

# mode:"read" — read/compute only (workspace reads, docs, web, sandboxed run).
SUBAGENT_READ_TOOLS = frozenset({
    "ws_ls", "ws_read", "read_document", "web_search", "fetch_url",
    "run_python", "run_shell", "get_datetime",
})
# mode:"build" adds the write/act tools (build mode only).
SUBAGENT_BUILD_TOOLS = SUBAGENT_READ_TOOLS | frozenset({
    "ws_write", "ws_edit", "ws_mkdir",
    "build_pptx", "build_xlsx", "build_docx", "build_pdf",
})
# Hard exclusions whatever the mode: ws_cd mutates the global active_project;
# request_resources parks the turn waiting for the user; call_subagent itself
# would recurse (the depth guard is a second line of defence).
SUBAGENT_NEVER = frozenset({"call_subagent", "ws_cd", "request_resources"})

SUBAGENT_SYSTEM_PROMPT = (
    "You are a focused sub-agent working on ONE delegated task. You do not see "
    "the parent conversation and you cannot ask questions — do the task with the "
    "tools you have and finish with a concise final answer that contains "
    "everything the caller asked for. Use tools only when they are needed; do "
    "not narrate. Messages starting with [system note — are system metadata, "
    "never mention them."
)


SUBAGENT_MAX_MODEL_CHARS = 200
# Phase D: named sub-agent profiles — [{label, model, base_url, think, description?}]
SUBAGENT_MAX_PROFILES = 20
SUBAGENT_MAX_LABEL_CHARS = 40
SUBAGENT_MAX_DESC_CHARS = 200
SUBAGENT_MAX_URL_CHARS = 500


def _clean_base_url(raw):
    v = str(raw or "").strip()
    if v and not v.lower().startswith(("http://", "https://")):
        raise ValueError(f"base_url must be an http(s) URL (got {v[:60]!r})")
    return v[:SUBAGENT_MAX_URL_CHARS]


def clean_subagent_profiles(raw):
    """Validate a subagent_profiles list (PATCH /api/settings). Raises
    ValueError with a teaching message; returns the cleaned list.
    Each profile: {label, model, base_url, think, description} — label is
    required, unique (case-insensitive), capped; model/base_url/think may be
    empty (empty = fall back to the global subagent_* setting / parent)."""
    if not isinstance(raw, list):
        raise ValueError("subagent_profiles must be a list of {label, model, base_url, think, description}")
    if len(raw) > SUBAGENT_MAX_PROFILES:
        raise ValueError(f"too many sub-agent profiles (max {SUBAGENT_MAX_PROFILES})")
    seen = set()
    clean = []
    for p in raw:
        if not isinstance(p, dict):
            raise ValueError("each sub-agent profile must be an object")
        label = str(p.get("label") or "").strip()
        if not label:
            raise ValueError("sub-agent profiles need a label (the orchestrator reads it)")
        label = label[:SUBAGENT_MAX_LABEL_CHARS]
        key = label.lower()
        if key in seen:
            raise ValueError(f"duplicate sub-agent profile label: {label}")
        seen.add(key)
        try:
            base_url = _clean_base_url(p.get("base_url"))
        except ValueError as exc:
            raise ValueError(f"profile {label!r}: {exc}")
        think_raw = p.get("think")
        think = ""
        if think_raw is not None and str(think_raw).strip():
            try:
                think = store.normalize_think(think_raw) or ""
            except ValueError as exc:
                raise ValueError(f"profile {label!r} think: {exc}")
        clean.append({
            "label": label,
            "model": str(p.get("model") or "").strip()[:SUBAGENT_MAX_MODEL_CHARS],
            "base_url": base_url,
            "think": think,
            "description": str(p.get("description") or "").strip()[:SUBAGENT_MAX_DESC_CHARS],
        })
    return clean


def load_subagent_profiles():
    """The persisted subagent_profiles setting as a cleaned list (junk dropped,
    never raises — a corrupt setting degrades to no profiles)."""
    raw = store.get_setting("subagent_profiles")
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    try:
        return clean_subagent_profiles(parsed)
    except ValueError:
        return []


def resolve_subagent_profile(arguments):
    """Look up a profile by its label (case-insensitive). Returns the profile
    dict or None when no `profile` arg was given. Raises ValueError when a
    label was given but no profile matches (the caller turns it into a
    teaching tool result listing the available labels)."""
    raw = arguments.get("profile")
    if not isinstance(raw, str) or not raw.strip():
        return None
    want = raw.strip().lower()
    profiles = load_subagent_profiles()
    for p in profiles:
        if p["label"].lower() == want:
            return p
    labels = ", ".join(p["label"] for p in profiles) or "none configured"
    raise ValueError(f"no sub-agent profile named {raw.strip()!r} — available: {labels}")


def subagent_profiles_text():
    """One-line-per-profile listing for the orchestrator (tool description +
    directive). Empty string when no profiles are configured."""
    profiles = load_subagent_profiles()
    if not profiles:
        return ""
    lines = ["Configured sub-agent profiles — pass profile='<label>' to call_subagent to use one:"]
    for p in profiles:
        bits = []
        if p.get("description"):
            bits.append(p["description"])
        bits.append(f"model: {p['model'] or 'parent model'}")
        bits.append(f"server: {p['base_url'] or 'parent engine'}")
        if p.get("think"):
            bits.append(f"think: {p['think']}")
        lines.append(f"- {p['label']} — " + " · ".join(bits))
    return "\n".join(lines)


def inject_subagent_profiles(tools):
    """Return a copy of the tool list with the call_subagent description
    enriched with the configured profiles (TOOLS itself is never mutated)."""
    text = subagent_profiles_text()
    if not text or not tools:
        return tools
    out = []
    for t in tools:
        fn = t.get("function") or {}
        if fn.get("name") == "call_subagent":
            t = {**t, "function": {**fn, "description": fn.get("description", "") + "\n\n" + text}}
        out.append(t)
    return out


def resolve_subagent_model(arguments, ctx, profile=None):
    """Sub-agent model: per-call `model` arg > profile model > subagent_model
    setting > parent."""
    arg = arguments.get("model")
    if isinstance(arg, str) and arg.strip():
        return arg.strip()[:SUBAGENT_MAX_MODEL_CHARS]
    if profile and profile.get("model"):
        return profile["model"][:SUBAGENT_MAX_MODEL_CHARS]
    setting = (store.get_setting("subagent_model") or "").strip()
    if setting:
        return setting[:SUBAGENT_MAX_MODEL_CHARS]
    return ctx.model


def resolve_subagent_think(arguments, profile=None):
    """Sub-agent think: per-call `think` arg > profile think > subagent_think
    setting > false. Returns the wire value the engines expect
    (False / True / low|medium|high)."""
    raw = arguments.get("think")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raw = (profile or {}).get("think") or store.get_setting("subagent_think")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return False
    try:
        canon = store.normalize_think(raw)
    except ValueError:
        return False
    if canon is None:
        return False
    return ollama.normalize_think_param(canon)


def resolve_subagent_engine(ctx, profile=None):
    """Sub-agent engine: profile base_url > subagent_base_url setting > parent
    engine. A non-empty base URL builds an OpenAICompat for that server
    (reusing compat_api_key when set)."""
    base = ((profile or {}).get("base_url") or store.get_setting("subagent_base_url") or "").strip()
    if not base:
        return ctx.engine
    key = store.get_setting("compat_api_key") or ""
    try:
        return engine_registry.get_engine(provider="openai_compat", base_url=base, api_key=key)
    except Exception:
        return ctx.engine


def subagent_tool_names(ctx, mode):
    """The sub-agent's armed set: parent armed ∩ mode set − never-set − disabled.
    Disabled tools are already out of the parent's armed set; subtracting
    disabled_set() again keeps the guarantee even for a hand-built ctx."""
    base = SUBAGENT_BUILD_TOOLS if mode == "build" else SUBAGENT_READ_TOOLS
    off = tool_registry.disabled_set()
    return {n for n in ctx.armed if n in base and n not in SUBAGENT_NEVER and n not in off}


def _short(text, cap):
    text = " ".join(str(text or "").split())
    return text if len(text) <= cap else text[: cap - 1] + "…"


def _subagent_tool_summary(t):
    """One compact trace entry for a nested-loop tool event:
    ws_ls(".") ok / ws_read("a.py") 4.2kb / run_python exit 0 / web_search("q") ok."""
    name = t.get("name") or "?"
    out = t.get("output") or ""
    path = t.get("path") or ""
    exit_code = t.get("exit")
    arg = ""
    if name in ("ws_ls", "ws_read", "ws_write", "ws_edit", "ws_mkdir"):
        arg = path or "."
    elif name == "read_document":
        m = re.match(r"\[doc (\d+)", out)
        arg = f"doc {m.group(1)}" if m else ""
    elif name == "web_search":
        m = re.search(r"for '([^']*)'", out)
        arg = _short(m.group(1), 40) if m else ""
    elif name == "fetch_url":
        m = re.match(r"\[fetch_url: ([^\]]*)\]", out)
        arg = _short(m.group(1), 40) if m else ""
    elif name in ("build_pptx", "build_xlsx", "build_docx", "build_pdf"):
        m = re.match(r"\[[a-z]+ ok\] ([^ ]+)", out)
        arg = m.group(1) if m else ""
    if exit_code is not None:
        if name in ("run_python", "run_shell"):
            if "killed: 30s timeout" in out:
                status = "timeout"
            else:
                status = f"exit {exit_code}"
        else:
            status = "ok" if exit_code == 0 else "error"
    elif name == "web_search":
        status = "ok" if out.startswith("[web_search (") else "failed"
    elif name == "fetch_url":
        status = "ok" if out.startswith("[fetch_url:") else "failed"
    elif name == "read_document":
        status = "ok" if out.startswith("[doc ") else "error"
    elif name == "get_datetime":
        status = "ok" if out.startswith("[OS clock]") else "error"
    else:
        # anything else reaching here is a refusal/unknown-tool text
        status = "ok" if not out.startswith("[") else "error"
    if name == "ws_read" and status == "ok":
        m = re.search(r"\((\d+) chars", out)
        if m:
            n = int(m.group(1))
            status = f"{n / 1024:.1f}kb" if n >= 1024 else f"{n}b"
    call = f'{name}("{arg}")' if arg else name
    return f"{call} {status}"


def _format_subagent_result(model, rounds, tool_calls, answer, trace, timed_out=False,
                            timeout_s=0, error=None, profile_label="", evict_note=""):
    """The parent-facing tool result: header + final answer + compact trace,
    capped at SUBAGENT_MAX_OUTPUT_CHARS (the answer is trimmed first)."""
    r_word = "round" if rounds == 1 else "rounds"
    c_word = "call" if tool_calls == 1 else "calls"
    who = f"{profile_label} · {model}" if profile_label else model
    header = f"[subagent · {who} · {rounds} {r_word} · {tool_calls} tool {c_word}]"
    head = [header]
    if evict_note:
        head.append(f"[{evict_note.strip(' ·')} — reloads on the next round]")
    if timed_out:
        head.append(f"[timed out after {timeout_s}s — the sub-agent was stopped]")
    if error:
        head.append(f"[subagent error: {error}]")
    trace_text = "; ".join(trace) if trace else "none"
    if len(trace_text) > SUBAGENT_MAX_TRACE_CHARS:
        trace_text = trace_text[:SUBAGENT_MAX_TRACE_CHARS].rstrip() + "; ...(trace truncated)"
    tail = f"[trace: {trace_text}]"
    body = answer.strip() or "[the sub-agent returned no answer]"
    budget = SUBAGENT_MAX_OUTPUT_CHARS - len("\n".join(head)) - len(tail) - 2
    if len(body) > budget:
        marker = "\n...[sub-agent answer truncated]..."
        keep = budget - len(marker)
        body = (body[:keep].rstrip() + marker) if keep >= 200 else body[: max(0, budget)]
    return "\n".join(head + [body, tail])


class _CountingEngine:
    """Wraps the parent engine for the sub-agent: counts stream_chat rounds
    (one per model round — consecutive tool rounds emit no deltas, so the
    event stream alone cannot count them) and delegates everything else."""
    def __init__(self, inner):
        self.inner = inner
        self.rounds = 0

    async def stream_chat(self, *args, **kwargs):
        self.rounds += 1
        async for chunk in self.inner.stream_chat(*args, **kwargs):
            yield chunk


async def run_subagent(arguments, ctx, result_box=None):
    """Run the nested tool loop for one call_subagent call.

    Async generator: yields the parent-facing subagent_* events as they happen
    and stores the ToolOutcome in `result_box["outcome"]` when done (async
    generators cannot return a value). The sub-agent's own stream chunks are
    consumed here and never forwarded to the parent stream; its transcript is
    never written to the conversation DB (persist=False) — only the single
    tool row the parent loop writes."""
    box = result_box if result_box is not None else {}
    task = ""

    def finish(outcome):
        if not outcome.code:
            outcome.code = task  # the tool event echoes the task like run_python's code
        box["outcome"] = outcome
        return outcome

    if ctx.depth >= 1:
        finish(ToolOutcome(
            result={"exit": 1},
            result_text="[call_subagent rejected: sub-agents cannot call sub-agents (depth limit 1)]",
        ))
        return
    if not isinstance(arguments, dict):
        arguments = {}
    task = str(arguments.get("task") or "").strip()[:SUBAGENT_MAX_TASK_CHARS]
    if not task:
        finish(ToolOutcome(
            result={"exit": 1},
            result_text="[call_subagent rejected: 'task' is required — give the sub-agent a complete, self-contained instruction]",
        ))
        return
    mode = str(arguments.get("mode") or "read").strip().lower()
    if mode not in ("read", "build"):
        mode = "read"
    if mode == "build" and not ctx.code_mode:
        finish(ToolOutcome(
            result={"exit": 1},
            result_text="[call_subagent rejected: mode 'build' is only available in build mode — use mode 'read' here, or switch to build mode]",
        ))
        return
    try:
        max_rounds = int(arguments.get("max_rounds") or SUBAGENT_DEFAULT_ROUNDS)
    except (TypeError, ValueError):
        max_rounds = SUBAGENT_DEFAULT_ROUNDS
    max_rounds = max(1, min(max_rounds, SUBAGENT_MAX_ROUNDS))
    try:
        timeout_s = int(arguments.get("timeout_s") or SUBAGENT_DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        timeout_s = SUBAGENT_DEFAULT_TIMEOUT
    timeout_s = max(SUBAGENT_MIN_TIMEOUT, min(timeout_s, SUBAGENT_MAX_TIMEOUT))
    context = str(arguments.get("context") or "").strip()[:SUBAGENT_MAX_CONTEXT_CHARS]
    # Phase D: an optional profile label selects a named sub-agent profile;
    # an unknown label is refused with the list of available labels.
    try:
        profile = resolve_subagent_profile(arguments)
    except ValueError as exc:
        finish(ToolOutcome(result={"exit": 1}, result_text=f"[call_subagent rejected: {exc}]"))
        return
    profile_label = profile["label"] if profile else ""
    # Resolution: per-call arg > profile > setting > parent/default.
    model = resolve_subagent_model(arguments, ctx, profile)
    sub_think = resolve_subagent_think(arguments, profile)
    sub_engine = resolve_subagent_engine(ctx, profile)
    # VRAM-aware eviction: only when the sub-agent shares the parent's local
    # engine with a different model (a cloud/other server never touches the
    # orchestrator's VRAM).
    evict_note = await vram.evict_for_subagent(ctx, sub_engine, model)

    names = subagent_tool_names(ctx, mode)
    pool = ctx.tools or []
    sub_tools = [t for t in pool if t["function"]["name"] in names]
    sub_armed = {t["function"]["name"] for t in sub_tools}

    sys_parts = [SUBAGENT_SYSTEM_PROMPT]
    if sub_armed & {"ws_ls", "ws_read", "ws_write", "ws_edit", "ws_mkdir"}:
        sys_parts.append(
            f"Workspace: ROOT={workspace.root()} PROJECT={workspace.project_dir()} — "
            "paths are relative to PROJECT; stay inside ROOT."
        )
    user_msg = f"Task: {task}"
    if context:
        user_msg += f"\n\nContext:\n{context}"
    working = [{"role": "user", "content": user_msg}]

    counter = _CountingEngine(sub_engine)
    sub_ctx = ToolContext(
        conversation_id=ctx.conversation_id,
        model=model,
        engine=counter,
        sys_prompt="\n\n".join(sys_parts),
        temperature=ctx.temperature,
        context_length=ctx.context_length,
        think=sub_think,
        tools=sub_tools or None,
        armed=sub_armed,
        tool_names=frozenset(sub_armed),
        code_mode=ctx.code_mode,
        persist=False,
        max_rounds=max_rounds,
        depth=ctx.depth + 1,
    )

    sid = uuid.uuid4().hex[:8]
    yield {"subagent_start": {"id": sid, "model": model, "profile": profile_label, "task": _short(task, 200)}}

    queue = asyncio.Queue()
    state = {"answer": "", "tool_calls": 0, "trace": [], "error": None}

    async def driver():
        try:
            async for ev in run_tool_loop(sub_ctx, working):
                if "delta" in ev:
                    state["answer"] += ev["delta"]
                elif "tool" in ev:
                    t = ev["tool"]
                    state["tool_calls"] += 1
                    summary = _subagent_tool_summary(t)
                    state["trace"].append(summary)
                    queue.put_nowait({"subagent_tool": {"id": sid, "name": t.get("name"), "summary": summary}})
                elif "error" in ev:
                    state["error"] = str(ev["error"])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            state["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            queue.put_nowait(None)

    task_handle = asyncio.create_task(driver())
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    timed_out = False
    try:
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                timed_out = True
                break
            try:
                item = await asyncio.wait_for(queue.get(), remaining)
            except asyncio.TimeoutError:
                timed_out = True
                break
            if item is None:
                break
            yield item
    finally:
        if not task_handle.done():
            task_handle.cancel()
            try:
                await task_handle
            except (asyncio.CancelledError, Exception):
                pass

    answer = re.sub(r"^\s*<think(?:ing)?>.*?(?:</think(?:ing)?>|\Z)\s*", "", state["answer"], flags=re.S).strip()
    rounds = counter.rounds or 1
    text = _format_subagent_result(
        model, rounds, state["tool_calls"], answer, state["trace"],
        timed_out=timed_out, timeout_s=timeout_s, error=state["error"],
        profile_label=profile_label, evict_note=evict_note,
    )
    status = "timeout" if timed_out else ("error" if state["error"] else "ok")
    yield {"subagent_done": {"id": sid, "rounds": rounds, "tool_calls": state["tool_calls"], "status": status}}
    finish(ToolOutcome(result={"exit": 0 if status == "ok" else 1}, result_text=text))


async def _drain_subagent(arguments, ctx):
    """Consume run_subagent's events (discarded) and return its ToolOutcome —
    the execute_tool path for direct callers (the parent loop drives the
    generator itself so the subagent_* events reach the NDJSON stream)."""
    box = {}
    agen = run_subagent(arguments, ctx, box)
    try:
        async for _ in agen:
            pass
    finally:
        await agen.aclose()
    return box.get("outcome") or ToolOutcome(result={"exit": 1}, result_text="[subagent error: no result]")


# ---- generate_image (diffusion Phase 0): one image from a configured server ----
# Phase 1 args (reference/strength/mask/save_to) are rejected with a clear
# message rather than silently ignored — image editing and workspace saving
# arrive with the a1111 adapter + workspace.write_bytes.
GENERATE_IMAGE_PHASE1_ARGS = ("reference", "strength", "mask", "save_to")


async def _generate_image(arguments, ctx):
    """generate_image tool: call the configured diffusion server, store the
    result as a chat attachment, return a small result + markdown link."""
    for k in GENERATE_IMAGE_PHASE1_ARGS:
        v = arguments.get(k)
        if v not in (None, "", 0, False):
            return ToolOutcome(result={"exit": 1}, result_text=(
                f"[generate_image rejected: '{k}' is not supported yet — image editing "
                "(reference/strength/mask) and workspace saving (save_to) arrive in a later "
                "phase; call generate_image with prompt (+ optional negative_prompt, width, "
                "height, steps, cfg, seed, profile) only]"
            ))
    prompt = str(arguments.get("prompt") or "").strip()
    if not prompt:
        return ToolOutcome(result={"exit": 1}, result_text=(
            "[generate_image rejected: 'prompt' is required — describe the image you want]"
        ))
    if len(prompt) > diffusion.MAX_PROMPT_CHARS:
        return ToolOutcome(result={"exit": 1}, result_text=(
            f"[generate_image rejected: prompt is too long ({len(prompt)} chars — "
            f"max {diffusion.MAX_PROMPT_CHARS})]"
        ))
    negative = arguments.get("negative_prompt")
    negative = str(negative).strip() if negative is not None else ""
    try:
        profile = diffusion.resolve_diffusion_profile(arguments)
    except ValueError as exc:
        return ToolOutcome(result={"exit": 1}, result_text=f"[generate_image rejected: {exc}]")

    def _num(key):
        v = arguments.get(key)
        if v is None or v == "":
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    width, height, steps, cfg, seed = (_num(k) for k in ("width", "height", "steps", "cfg", "seed"))
    sampler = str(arguments.get("sampler") or "").strip() or None
    scheduler = str(arguments.get("scheduler") or "").strip() or None
    # image_start/image_done: the UI shows a spinner for the whole render
    # (30s–5min on a local server). run_tool_loop drains ctx.events live.
    ctx.events.append({"image_start": {
        "profile": profile["label"],
        "prompt": prompt[:120],
        "width": int(width) if width is not None else None,
        "height": int(height) if height is not None else None,
    }})
    # VRAM-aware eviction: a local diffusion server needs the volume the
    # orchestrator is holding; the next engine call reloads it automatically.
    evict_note = await vram.evict_for_diffusion(profile, ctx)
    try:
        res = await diffusion.generate_image(
            profile,
            prompt=prompt,
            negative_prompt=negative or None,
            width=int(width) if width is not None else None,
            height=int(height) if height is not None else None,
            steps=int(steps) if steps is not None else None,
            cfg=cfg,
            seed=int(seed) if seed is not None else None,
            sampler=sampler,
            scheduler=scheduler,
        )
    except Exception as exc:
        ctx.events.append({"image_done": {"ok": False, "error": str(exc)}})
        return ToolOutcome(result={"exit": 1}, result_text=(
            f"[image error: {exc}]\n"
            f"[fallback: the image was NOT generated. Do not retry more than once. "
            f"Reply to the user with the prompt text you used (\"{prompt}\") so they can "
            "run it themselves in a diffusion UI, and briefly say why generation failed.]"
        ))

    # [image N] = the conversation-wide image number attach_to_message will
    # assign when run_tool_loop links this attachment to the tool row.
    n = store.max_attachment_idx(ctx.conversation_id, "image") + 1
    base = f"generated-{n}"
    used = {a.get("filename") for a in store.get_attachments_for_conversation(ctx.conversation_id)}
    filename = f"{base}{res['ext']}"
    k = 2
    while filename in used:
        filename = f"{base}-{k}{res['ext']}"
        k += 1
    try:
        import main as _main  # lazy: main imports agent_loop at module load
        ref = _main._store_attachment(ctx.conversation_id, filename, res["mime"], res["data"])
    except Exception as exc:
        detail = getattr(exc, "detail", None) or str(exc)
        ctx.events.append({"image_done": {"ok": False, "error": str(detail)}})
        return ToolOutcome(result={"exit": 1}, result_text=(
            f"[image error: generated the image but could not save it to this chat: {detail}]"
        ))
    bits = [filename, f"{res['width']}x{res['height']}", f"{res['elapsed']:g}s"]
    if res.get("seed") is not None:
        bits.append(f"seed {res['seed']}")
    if res.get("steps") is not None:
        bits.append(f"steps {res['steps']}")
    if res.get("sampler"):
        bits.append(f"sampler {res['sampler']}")
    if res.get("scheduler"):
        bits.append(f"scheduler {res['scheduler']}")
    bits.append(f"[image {n}]")
    ctx.events.append({"image_done": {
        "ok": True, "filename": filename, "elapsed": res["elapsed"],
    }})
    sd_status = await diffusion.sd_server_status(profile)
    sd_line = ""
    if sd_status:
        sd_text = diffusion.sd_status_text(sd_status)
        if sd_text:
            sd_line = f"\n[server model: {sd_text}]"
    result_text = (
        f"[image ok] " + " · ".join(bits) + evict_note + sd_line + "\n"
        f"![{filename}](/api/attachments/{ref['id']})"
    )
    return ToolOutcome(
        result={"exit": 0, "image": {
            "attachment_id": ref["id"], "filename": filename,
            "width": res["width"], "height": res["height"],
            "seed": res.get("seed"), "elapsed": res["elapsed"],
            "steps": res.get("steps"),
            "sampler": res.get("sampler"), "scheduler": res.get("scheduler"),
            "profile": profile["label"],
        }},
        result_text=result_text,
    )


async def execute_tool(name, arguments, ctx):
    """Run ONE tool call through the tier gate + the dispatch chain.

    No events and no DB writes here — run_tool_loop owns those, so a caller
    (the chat handler, a sub-agent) decides what to emit and store."""
    if not isinstance(arguments, dict):
        arguments = {}
    code = str(arguments.get("code") or "") if name == "run_python" else ""
    ws_path = str(arguments.get("path") or "")
    # Defaults first: no dispatch branch may leave these unbound
    # (a missing assignment used to raise UnboundLocalError after
    # tool_start and silently kill the stream), and a later tool
    # call must never reuse the previous call's result text.
    result = None
    result_text = f"[internal error: tool '{name}' produced no result — tell the user and continue]"
    # TIER GATE first: a leaky/rogue model calling a tool the mode
    # did not arm gets a refusal, not execution (casual = read/
    # compute; ws_* + builders are build-mode only).
    armed = ctx.armed
    if name not in armed:
        result = None
        if name in ctx.tool_names and name in tool_registry.disabled_set():
            # disabled by the user in Extensions → Built-ins: refuse
            # it the same way the tier gate refuses a build-only
            # tool in casual — the model never executes it.
            result_text = (
                f"[{name} is disabled (Extensions → Built-ins). Tell the user in one "
                "short line to re-enable it there if they need it]"
            )
        else:
            result_text = (
                f"[{name} is not available in this mode (casual = read/compute only). "
                "If the task needs workspace files or saved artifacts, tell the user "
                "in one short line to switch to build mode]"
            )
    elif name == "run_python":
        try:
            result = await runner.run_python(
                code,
                sandboxed=store.get_setting("sandbox_tools") != "0",
                cwd=str(workspace.project_dir()),
                backend=store.get_setting("sandbox_backend") or "auto",
            )
            result_text = tool_result_text(result)
        except Exception as exc:
            result = None
            result_text = f"[execution error: {exc}]"
    elif name == "run_shell":
        script = str(arguments.get("script") or arguments.get("code") or "")
        try:
            result = await runner.run_shell(
                script,
                sandboxed=store.get_setting("sandbox_tools") != "0",
                cwd=str(workspace.project_dir()),
                backend=store.get_setting("sandbox_backend") or "auto",
            )
            result_text = tool_result_text(result)
        except Exception as exc:
            result = None
            result_text = f"[execution error: {exc}]"
    elif name == "web_search":
        try:
            query = str(arguments.get("query") or "").strip()
            res = await websearch.search(query)
            if res.get("ok"):
                lines = [f"{i}. {r['title']}\n   {r['url']}" + (f"\n   {r['snippet']}" if r["snippet"] else "")
                         for i, r in enumerate(res["results"], 1)]
                result_text = (f"[web_search ({res['backend']}): {len(res['results'])} results for {query!r}]\n"
                               + "\n".join(lines) if lines else f"[web_search ({res['backend']}): no results for {query!r} — try different words]")
            else:
                result_text = f"[web_search failed: {res.get('error')}]"
        except Exception as exc:
            result_text = f"[web_search error: {exc}]"
    elif name == "fetch_url":
        try:
            res = await websearch.fetch_page(str(arguments.get("url") or ""))
            if res.get("ok"):
                result_text = (f"[fetch_url: {res.get('title') or res['url']}]\n{res['text']}"
                               + ("\n[truncated]" if len(res["text"]) >= 20000 else ""))
            else:
                result_text = f"[fetch_url failed: {res.get('error')}]"
        except Exception as exc:
            result_text = f"[fetch_url error: {exc}]"
    elif name == "get_datetime":
        import datetime as _dt
        now = _dt.datetime.now().astimezone()  # the OS clock, tz-aware
        result_text = (
            f"[OS clock] {now.strftime('%A, %d %B %Y %H:%M:%S')} "
            f"{now.strftime('%z')} ({now.tzinfo})\n"
            f"ISO: {now.isoformat()}\nepoch: {int(now.timestamp())}"
        )
    elif name in ("ws_ls", "ws_read", "ws_write", "ws_edit", "ws_mkdir", "ws_cd"):
        try:
            if name == "ws_ls":
                ws_res = workspace.ls(ws_path)
            elif name == "ws_read":
                ws_res = workspace.read(ws_path)
            elif name == "ws_write":
                ws_res = workspace.write(ws_path, arguments.get("content") or "")
            elif name == "ws_edit":
                ws_res = workspace.edit(ws_path, arguments.get("find") or "", arguments.get("replacement") or "")
            elif name == "ws_cd":
                # mkdir-if-missing + switch, atomically: starting a
                # new project is always "new folder, then enter it".
                target = str(arguments.get("project") or arguments.get("path") or "").strip()
                if not target:
                    ws_res = {"ok": False, "error": "name the project folder to cd into"}
                else:
                    made = workspace.mkdir(target)
                    if not made.get("ok"):
                        ws_res = made
                    else:
                        shown = workspace.set_active_project(target)
                        ws_res = {"ok": True, "path": shown, "created": not made.get("exists", True)}
                result = {"exit": 0 if ws_res.get("ok") else 1, "ws": ws_res}
                result_text = (
                    f"[project: {ws_res['path']}"
                    + (" — created]" if ws_res.get("created") else "]")
                    if ws_res.get("ok")
                    else f"[denied/error: {ws_res.get('error')}]"
                )
            else:
                ws_res = workspace.mkdir(ws_path)
            if name != "ws_cd":
                result = {"exit": 0 if ws_res.get("ok") else 1, "ws": ws_res}
                result_text = format_ws_result(ws_res)
            if name in ("ws_cd", "ws_mkdir"):
                # refresh the header/auto-context project info
                ws_path = ""
        except Exception as exc:
            result = None
            result_text = f"[workspace error: {exc}]"
    elif name == "build_pptx":
        args = dict(arguments)
        if "slides" not in args and args.get("code"):
            # finalize_tool_call parks unparseable-JSON args under
            # "code" (its run_python fallback) — recover the real
            # outline from that string before giving up.
            try:
                recovered = json.loads(str(args["code"]))
                if isinstance(recovered, dict):
                    args = recovered
            except (json.JSONDecodeError, TypeError):
                pass
        try:
            res = pptx_builder.build_deck(args, workspace.project_dir())
            result = {"exit": 0, "ws": res}
            result_text = format_pptx_result(res)
            # The preview player is plain html — reuse the artifact
            # pane bridge by reporting it as the event path.
            ws_path = res["preview"]
        except pptx_builder.OutlineError as exc:
            result = {"exit": 1, "ws": {"ok": False, "error": str(exc)}}
            result_text = f"[pptx outline rejected: {exc}]"
        except Exception as exc:
            result = None
            result_text = f"[pptx error: {exc}]"
    elif name in ("build_xlsx", "build_docx", "build_pdf"):
        args = dict(arguments)
        body_keys = ("sheets", "blocks", "rows") if name == "build_xlsx" else ("blocks",)
        if not any(k in args for k in body_keys) and args.get("code"):
            # finalize_tool_call parks unparseable-JSON args under
            # "code" (its run_python fallback) — recover first.
            try:
                recovered = json.loads(str(args["code"]))
                if isinstance(recovered, dict):
                    args = recovered
            except (json.JSONDecodeError, TypeError):
                pass
        try:
            if name == "build_xlsx":
                res = doc_builders.build_xlsx(args, workspace.project_dir())
            elif name == "build_docx":
                res = doc_builders.build_docx(args, workspace.project_dir())
            else:
                res = doc_builders.build_pdf(args, workspace.project_dir())
            result = {"exit": 0, "ws": res}
            result_text = format_doc_result(res, name.replace("build_", ""))
            ws_path = res["preview"]
        except doc_builders.OutlineError as exc:
            result = {"exit": 1, "ws": {"ok": False, "error": str(exc)}}
            result_text = f"[{name} outline rejected: {exc}]"
        except Exception as exc:
            result = None
            result_text = f"[{name} error: {exc}]"
    elif name == "read_document":
        result = None
        result_text = read_document_slice(ctx.conversation_id, arguments)
    elif name == "request_resources":
        result = None
        try:
            items = clean_resource_items(arguments.get("items"))
        except ValueError as exc:
            # Teaching error: the model fixes its own arguments.
            result = {"exit": 1}
            result_text = f"[request_resources rejected: {exc} — fix the arguments and call it again]"
        else:
            store.create_resource_request(ctx.conversation_id, items)
            result = {"exit": 0}
            result_text = format_resource_request(items)
    elif name == "call_subagent":
        return await _drain_subagent(arguments, ctx)
    elif name == "generate_image":
        return await _generate_image(arguments, ctx)
    elif name == "save_context":
        summary = str(arguments.get("summary") or "").strip()
        if not summary:
            result = {"exit": 1}
            result_text = (
                "[save_context rejected: 'summary' is required — write the compact AGENTS.md "
                "summary (Goal / Decisions / State / Files / Next / User prefs)]"
            )
        else:
            saved = context_summary.write_summary(ctx.conversation_id, ctx.code_mode, summary)
            if saved.get("ok"):
                result = {"exit": 0, "ws": saved}
                result_text = f"[context saved] {saved['path']} · {saved['chars']} chars"
            else:
                result = {"exit": 1}
                result_text = f"[save_context error: {saved.get('error')}]"
    else:
        result = None
        result_text = f"Unknown tool: {name}. Available: {', '.join(sorted(armed)) or '(none)'}."
    return ToolOutcome(result=result, result_text=result_text, ws_path=ws_path, code=code)


# ---- context conservation: how full is the window? -------------------------
# Thresholds are settings (context_warn_pct / context_fork_pct); the loop
# reports usage after each completed round and the frontend shows the banner
# once per conversation until the user forks or dismisses.
CONTEXT_WARN_DEFAULT = 0.80
CONTEXT_FORK_DEFAULT = 0.99


def _pct_setting(key, default):
    """A 0-1 threshold setting; junk or out-of-range values degrade to default."""
    raw = store.get_setting(key)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return value if 0 < value <= 1 else default


def context_warn_pct():
    return _pct_setting("context_warn_pct", CONTEXT_WARN_DEFAULT)


def context_fork_pct():
    return _pct_setting("context_fork_pct", CONTEXT_FORK_DEFAULT)


async def context_usage(stats, ctx, working):
    """(used, limit) for the last completed round.

    used  = the engine's real stats.prompt_tokens (Ollama prompt_eval_count /
    OpenAI usage.prompt_tokens), falling back to a char/4 estimate of the
    outgoing payload when the server reports no usage.
    limit = the chat's context_length when set, else min(server_context,
    max_context) from the engine's capability probe, else stats.num_ctx."""
    used = 0
    if isinstance(stats, dict):
        try:
            used = int(stats.get("prompt_tokens") or 0)
        except (TypeError, ValueError):
            used = 0
    if used <= 0:
        chars = len(ctx.sys_prompt or "")
        for m in working or []:
            chars += len(str(m.get("content") or ""))
        used = chars // 4
    try:
        limit = int(ctx.context_length or 0)
    except (TypeError, ValueError):
        limit = 0
    if limit <= 0:
        try:
            caps = await ctx.engine.capabilities(ctx.model)
        except Exception:
            caps = {}
        try:
            server = int((caps or {}).get("server_context") or 0)
        except (TypeError, ValueError):
            server = 0
        try:
            trained = int((caps or {}).get("max_context") or 0)
        except (TypeError, ValueError):
            trained = 0
        if server and trained:
            limit = min(server, trained)
        else:
            limit = server or trained
    if limit <= 0 and isinstance(stats, dict):
        try:
            limit = int(stats.get("num_ctx") or 0)
        except (TypeError, ValueError):
            limit = 0
    return used, limit


def _drain_events(ctx):
    """Pop the mid-tool events a tool appended to ctx.events (image_start /
    image_done). execute_tool emits nothing itself, so this is the only way a
    long tool reaches the NDJSON stream while it is still running."""
    out = []
    while ctx.events:
        out.append(ctx.events.pop(0))
    return out


async def run_tool_loop(ctx, working):
    """The tool round loop from /api/chat, as an async generator of event dicts.

    `working` is the outgoing message list (mutated in place, exactly as the
    chat handler did). Yields the same dicts the handler used to json.dumps:
    stream chunks, {"tool_start": ...}, {"tool": ...}, {"done": ...}."""
    nudge_used = False  # one empty-after-thinking continuation per turn
    warned_levels = set()  # context_warn fires once per level per request
    tools = ctx.tools
    max_rounds = max(1, int(getattr(ctx, "max_rounds", MAX_TOOL_ROUNDS) or MAX_TOOL_ROUNDS))

    for round_idx in range(max_rounds + 2):
        with_tools = round_idx < max_rounds
        if round_idx == max_rounds and tools:
            working.append({"role": "user", "content": (
                "[system note — not from the user: tool budget used up, no more tool calls. "
                "Answer the user's question NOW in plain words, using only what the tool "
                "results above already contain. If they were insufficient, say so and give "
                "your best answer. No more thinking, no tool calls.]"
            )})
        text = ""
        stats = None
        pending_calls = []
        saved = False
        saved_id = None
        consumed = False

        def save():
            nonlocal saved, saved_id
            if saved or (not text.strip() and not pending_calls):
                return
            if ctx.persist:
                saved_id = store.add_message(
                    ctx.conversation_id,
                    "assistant",
                    "" if consumed else text.strip(),
                    stats,
                    tool_calls=[finalize_tool_call(tc) for tc in pending_calls] if pending_calls else None,
                )["id"]
            saved = True

        try:
            async for chunk in ctx.engine.stream_chat(
                ctx.model,
                working,
                ctx.sys_prompt,
                ctx.temperature,
                ctx.context_length,
                tools=tools if with_tools else None,
                think=ctx.think,
            ):
                if "error" in chunk:
                    save()
                    yield chunk
                    return
                if "tool_calls" in chunk:
                    accumulate_tool_calls(pending_calls, chunk["tool_calls"])
                    continue
                if "stats" in chunk:
                    stats = chunk["stats"]
                if "done" in chunk:
                    continue
                if "delta" in chunk:
                    text += chunk["delta"]
                yield chunk
            if with_tools and tools and not pending_calls:
                detected = detect_content_tool_call(text, ctx.tool_names)
                if detected:
                    pending_calls.append(detected)
                    consumed = True
        finally:
            save()

        # Context conservation: after a completed round, report how full the
        # window is (persisted turns only — a sub-agent's nested loop stays
        # silent). Once per level per request; the frontend keeps the
        # per-conversation dismissal.
        if ctx.persist:
            used, limit = await context_usage(stats, ctx, working)
            if used > 0 and limit > 0:
                pct = used / limit
                level = ("fork" if pct >= context_fork_pct()
                         else "warn" if pct >= context_warn_pct() else "")
                if level and level not in warned_levels:
                    warned_levels.add(level)
                    yield {"context_warn": {
                        "used": used, "limit": limit, "pct": round(pct, 4), "level": level,
                    }}

        if not pending_calls:
            # a round that produced THINKING but no answer and no tool
            # calls (small models burn the whole turn reasoning, then
            # stop — the user sees "thinking ..." and nothing else): nudge
            # ONCE and let the loop run again. The assistant turn was
            # already saved, so the nudge message just continues it.
            answer_text = re.sub(r"<think>.*?(?:</think>|$)", "", text, flags=re.S).strip()
            if not answer_text and nudge_used is False and round_idx <= max_rounds:
                nudge_used = True
                working.append({"role": "assistant", "content": text.strip()})
                working.append({"role": "user", "content": (
                    "[system note — not from the user: your previous reply ended after "
                    "the thinking block with NO answer. Reply to the user's last message "
                    "now, in plain words, no more thinking]"
                )})
                continue
            eval_count = stats["eval_count"] if stats else 0
            yield {"done": True, "eval_count": eval_count, "assistant_id": saved_id}
            return

        finalized = [finalize_tool_call(tc) for tc in pending_calls]
        working.append({"role": "assistant", "content": "" if consumed else text.strip(), "tool_calls": finalized})
        for call in finalized:
            name = call["function"]["name"]
            arguments = call["function"]["arguments"]
            yield {"tool_start": {"name": name}}
            if name == "call_subagent" and name in ctx.armed:
                # Drive the nested loop here so its subagent_* events reach
                # the parent stream live; its own chunks are consumed inside.
                box = {}
                agen = run_subagent(arguments, ctx, box)
                try:
                    async for ev in agen:
                        yield ev
                finally:
                    await agen.aclose()
                outcome = box.get("outcome") or ToolOutcome(
                    result={"exit": 1}, result_text="[subagent error: no result]")
            else:
                # Run the tool as a task and drain ctx.events while it works,
                # so a long tool (generate_image) streams image_start before
                # it finishes instead of both events arriving at the end.
                task = asyncio.create_task(execute_tool(name, arguments, ctx))
                try:
                    while not task.done():
                        for ev in _drain_events(ctx):
                            yield ev
                        await asyncio.sleep(0.05)
                    outcome = task.result()
                finally:
                    if not task.done():
                        task.cancel()
                for ev in _drain_events(ctx):
                    yield ev
            row = (store.add_message(ctx.conversation_id, "tool", outcome.result_text)
                   if ctx.persist else {"id": None})
            if (ctx.persist and row.get("id") and isinstance(outcome.result, dict)
                    and isinstance(outcome.result.get("image"), dict)
                    and outcome.result["image"].get("attachment_id")):
                # generated images become linked conversation attachments (the
                # [image N] label in the result text is the idx assigned here)
                try:
                    store.attach_to_message(
                        [outcome.result["image"]["attachment_id"]], row["id"], ctx.conversation_id
                    )
                except Exception:
                    pass
            working.append({"role": "tool", "content": outcome.result_text})
            yield {
                "tool": {
                    "name": name,
                    "code": outcome.code,
                    "path": outcome.ws_path if (name.startswith("ws_") or name.startswith("build_")) else "",
                    "output": outcome.result_text,
                    "id": row["id"],
                    "exit": outcome.result["exit"] if outcome.result else None,
                    "sandbox": (outcome.result or {}).get("sandbox") if name in ("run_python", "run_shell") else None,
                    "replaces_text": consumed,
                }
            }
