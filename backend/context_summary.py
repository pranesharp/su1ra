"""Context conservation: the AGENTS.md summary + fork seeding.

Two writers keep ONE compact summary of a conversation's durable context:

  - the model, through the `save_context` tool (agent_loop.execute_tool) —
    it updates the summary when it learns something durable, and
  - the backend, with a forced one-shot summary turn at fork time
    (POST /api/conversations/{id}/fork) — so a fork always starts from a
    fresh summary even if the model never wrote one.

Location: build mode with an active project -> <workspace_root>/<project>/
AGENTS.md (the working directory's repo; the model may gitignore it). Casual
— and build mode with no active project — -> DATA_DIR/summaries/<id>.md,
private to the chat and read back only for that chat's fork.

The summary is injected into the forked chat's SYSTEM PROMPT (an addendum,
never a fake user message) by inject_summary().
"""
import re
from pathlib import Path

import store
import workspace
from engines import registry as engine_registry

SUMMARY_FILENAME = "AGENTS.md"
# A summary is a compact hand-off, not a transcript: cap what the model may
# write and what the one-shot summarizer may return.
MAX_SUMMARY_CHARS = 12000
# Transcript text fed to the one-shot summarizer (the TAIL is kept — the most
# recent turns carry the live state).
SUMMARY_INPUT_CHARS = 24000
SUMMARY_MAX_TOKENS = 1200

# The six sections every summary carries. The model overwrites the whole file
# (save_context) so nothing stale survives a rewrite.
TEMPLATE = """# AGENTS.md — conversation context

## Goal
- (what the user is trying to get done)

## Decisions
- (choices already made — stack, formats, names, constraints)

## State
- (what is done, what is in progress, what is broken)

## Files
- (paths that matter, one line each)

## Next
- (the next concrete steps)

## User prefs
- (tone, style, tools, do-nots)
"""

SUMMARY_ADDENDUM_HEADER = (
    "[context summary carried over from the previous chat (AGENTS.md) — this is "
    "established context, not a new request. Continue from it; do not restate it "
    "unless the user asks.]"
)

# Reasoning is not part of the hand-off (same rule as build_history).
_THINK_RE = re.compile(r"^\s*<think(?:ing)?>.*?(?:</think(?:ing)?>|\Z)\s*", re.S)


def summaries_dir():
    """Private per-conversation summary directory (casual + project-less build)."""
    return store.DATA_DIR / "summaries"


def summary_path(conversation_id, code_mode=False):
    """Where this conversation's summary lives: the active project's AGENTS.md
    in build mode, else DATA_DIR/summaries/<conversation_id>.md."""
    if code_mode:
        try:
            if workspace.active_project():
                return workspace.project_dir() / SUMMARY_FILENAME
        except (ValueError, OSError):
            pass
    return summaries_dir() / f"{int(conversation_id)}.md"


def read_summary(conversation_id, code_mode=False):
    """The stored summary text ('' when there is none — never raises)."""
    try:
        path = summary_path(conversation_id, code_mode)
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""


def write_summary(conversation_id, code_mode, text):
    """Write the summary (capped). Returns {ok, path, chars} or {ok: False, error}."""
    body = (text or "").strip()
    if len(body) > MAX_SUMMARY_CHARS:
        body = body[:MAX_SUMMARY_CHARS].rstrip()
    try:
        path = summary_path(conversation_id, code_mode)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body + ("\n" if body else ""), encoding="utf-8")
    except (OSError, ValueError) as exc:
        return {"ok": False, "path": "", "chars": 0, "error": str(exc)}
    return {"ok": True, "path": str(path), "chars": len(body)}


def inject_summary(sys_prompt, text):
    """Append the summary to a system prompt as an addendum (empty text = the
    prompt unchanged, so a fork with no summary behaves like a fresh chat)."""
    body = (text or "").strip()
    if not body:
        return sys_prompt or ""
    block = f"{SUMMARY_ADDENDUM_HEADER}\n{body}"
    return f"{sys_prompt}\n\n{block}" if (sys_prompt or "").strip() else block


def transcript_text(messages, limit=SUMMARY_INPUT_CHARS):
    """Compact role-tagged transcript, thinking stripped, tail-capped."""
    lines = []
    for m in messages or []:
        role = (m.get("role") or "").upper()
        content = m.get("content") or ""
        if role == "ASSISTANT":
            content = _THINK_RE.sub("", content).lstrip()
        content = content.strip()
        if not content:
            continue
        lines.append(f"{role}: {content}")
    text = "\n\n".join(lines)
    if len(text) > limit:
        text = "...(earlier turns dropped)\n" + text[-limit:]
    return text


async def summarize_conversation(conversation, messages, engine=None, model=""):
    """One non-streaming engine call -> a compact AGENTS.md summary.

    Same one-shot pattern as main.one_shot_text (think off, no tools). Raises
    on any engine failure or an empty answer — the caller falls back to the
    stored summary."""
    model = model or (conversation or {}).get("model") or ""
    if not model:
        raise RuntimeError("no model for the summary turn")
    body = transcript_text(messages)
    if not body.strip():
        raise RuntimeError("nothing to summarize")
    engine = engine or engine_registry.engine_for_conversation(conversation)
    prompt = (
        "Rewrite this conversation as a compact AGENTS.md hand-off that a fresh "
        "chat can continue from. Keep every durable fact: the goal, decisions "
        "already made, the current state of the work, file paths that matter, the "
        "next concrete steps and the user's preferences. Drop pleasantries, "
        "reasoning and anything already superseded. Use exactly these sections "
        "and short bullets:\n\n"
        f"{TEMPLATE}\n\nCONVERSATION:\n{body}"
    )
    parts = []
    async for chunk in engine.stream_chat(
        model,
        [{"role": "user", "content": prompt}],
        "",
        0.2,
        0,
        tools=None,
        think=False,
        max_tokens=SUMMARY_MAX_TOKENS,
    ):
        if "error" in chunk:
            raise RuntimeError(chunk["error"])
        if "delta" in chunk:
            parts.append(chunk["delta"])
    text = "".join(parts)
    if " response" in text:
        text = text.rsplit(" response", 1)[1]
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2:
            text = "\n".join(lines[1:-1]).strip()
    if not text:
        raise RuntimeError("empty summary")
    return text[:MAX_SUMMARY_CHARS].rstrip()
