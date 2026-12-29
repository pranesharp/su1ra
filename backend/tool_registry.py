"""Built-in tool registry + the `disabled_tools` setting (Extensions manager).

The tool DEFINITIONS stay in main.py (TOOLS); this module is the metadata
table the Extensions manager and the chat handler read:

  id, kind ("tool" | "rail"), tier ("everywhere" | "build" | "rail"),
  modes, can_disable, description.

`everywhere` = read/compute, armed in casual + build; `build` = act (workspace
writes + artifact builders), build mode only. `rail` entries are the safety
invariants that are NOT tools and can NEVER be disabled (workspace boundary,
no-delete rule, tier gate, SSRF guard, sandbox default) — they are listed in
the UI as locked and rejected by validation if anyone tries to disable them.

The user's toggle is the `disabled_tools` setting: a JSON array of tool ids.
An empty/absent setting = today's behavior exactly (every tool armed).
"""
import json

import store

SETTING_KEY = "disabled_tools"

TOOL_REGISTRY = [
    # ---- everywhere tier: read/compute (casual + build) ----
    {"id": "run_python", "kind": "tool", "tier": "everywhere", "modes": ["casual", "build"],
     "can_disable": True,
     "description": "Run Python code in the sandbox (no user files, no network)"},
    {"id": "run_shell", "kind": "tool", "tier": "everywhere", "modes": ["casual", "build"],
     "can_disable": True,
     "description": "Run a short bash script in the sandbox (same isolation as run_python)"},
    {"id": "read_document", "kind": "tool", "tier": "everywhere", "modes": ["casual", "build"],
     "can_disable": True,
     "description": "Read an attached document by its [doc N] label"},
    {"id": "request_resources", "kind": "tool", "tier": "everywhere", "modes": ["casual", "build"],
     "can_disable": True,
     "description": "Ask the user for reference pages (resource cart)"},
    {"id": "web_search", "kind": "tool", "tier": "everywhere", "modes": ["casual", "build"],
     "can_disable": True,
     "description": "Search the web for live information"},
    {"id": "fetch_url", "kind": "tool", "tier": "everywhere", "modes": ["casual", "build"],
     "can_disable": True,
     "description": "Fetch one http(s) page as readable text (internal addresses blocked)"},
    {"id": "get_datetime", "kind": "tool", "tier": "everywhere", "modes": ["casual", "build"],
     "can_disable": True,
     "description": "Read the current OS date/time"},
    {"id": "call_subagent", "kind": "tool", "tier": "everywhere", "modes": ["casual", "build"],
     "can_disable": True,
     "description": "Delegate a focused sub-task to a fresh sub-agent (clean context; returns its answer + trace)"},
    {"id": "generate_image", "kind": "tool", "tier": "everywhere", "modes": ["casual", "build"],
     "can_disable": True,
     "description": "Generate an image from a prompt with a configured diffusion server (saved to the chat)"},
    {"id": "save_context", "kind": "tool", "tier": "everywhere", "modes": ["casual", "build"],
     "can_disable": True,
     "description": "Write a compact AGENTS.md summary of this chat (seeds a fork when the context fills)"},
    # ---- build tier: act (build mode only) ----
    {"id": "ws_ls", "kind": "tool", "tier": "build", "modes": ["build"],
     "can_disable": True,
     "description": "List a workspace directory"},
    {"id": "ws_read", "kind": "tool", "tier": "build", "modes": ["build"],
     "can_disable": True,
     "description": "Read a workspace file"},
    {"id": "ws_write", "kind": "tool", "tier": "build", "modes": ["build"],
     "can_disable": True,
     "description": "Create or overwrite a workspace file"},
    {"id": "ws_edit", "kind": "tool", "tier": "build", "modes": ["build"],
     "can_disable": True,
     "description": "Replace one exact anchor string in a workspace file"},
    {"id": "ws_cd", "kind": "tool", "tier": "build", "modes": ["build"],
     "can_disable": True,
     "description": "Switch the active project folder (creates it if missing)"},
    {"id": "ws_mkdir", "kind": "tool", "tier": "build", "modes": ["build"],
     "can_disable": True,
     "description": "Create a folder at the workspace root"},
    {"id": "build_pptx", "kind": "tool", "tier": "build", "modes": ["build"],
     "can_disable": True,
     "description": "Build a .pptx deck from a structured outline (+ HTML slide preview)"},
    {"id": "build_xlsx", "kind": "tool", "tier": "build", "modes": ["build"],
     "can_disable": True,
     "description": "Build an .xlsx workbook from structured rows (+ HTML preview)"},
    {"id": "build_docx", "kind": "tool", "tier": "build", "modes": ["build"],
     "can_disable": True,
     "description": "Build a .docx document from a block list (+ HTML preview)"},
    {"id": "build_pdf", "kind": "tool", "tier": "build", "modes": ["build"],
     "can_disable": True,
     "description": "Build a PDF from a block list (+ HTML preview)"},
    # ---- rails: safety invariants, NOT tools, never disableable ----
    {"id": "workspace_boundary", "kind": "rail", "tier": "rail", "modes": ["casual", "build"],
     "can_disable": False,
     "description": "Workspace tools resolve inside the workspace root only (safe_join)"},
    {"id": "no_delete_rule", "kind": "rail", "tier": "rail", "modes": ["casual", "build"],
     "can_disable": False,
     "description": "The model has no delete/rename tool — it creates, the user deletes"},
    {"id": "tier_gate", "kind": "rail", "tier": "rail", "modes": ["casual", "build"],
     "can_disable": False,
     "description": "Casual arms read/compute only; build-only tools are refused server-side"},
    {"id": "ssrf_guard", "kind": "rail", "tier": "rail", "modes": ["casual", "build"],
     "can_disable": False,
     "description": "web_search/fetch_url block internal and private addresses"},
    {"id": "sandbox_default", "kind": "rail", "tier": "rail", "modes": ["casual", "build"],
     "can_disable": False,
     "description": "Model code runs sandboxed by default (bwrap on Linux, WSL on Windows)"},
]

_BY_ID = {e["id"]: e for e in TOOL_REGISTRY}
TOOL_IDS = frozenset(e["id"] for e in TOOL_REGISTRY if e["kind"] == "tool")
RAIL_IDS = frozenset(e["id"] for e in TOOL_REGISTRY if e["kind"] == "rail")
DISABLEABLE_IDS = frozenset(e["id"] for e in TOOL_REGISTRY if e["can_disable"])


def entry(tool_id):
    return _BY_ID.get(tool_id)


def everywhere_ids():
    """Ids of the everywhere-tier tools (armed in casual + build)."""
    return frozenset(e["id"] for e in TOOL_REGISTRY
                     if e["kind"] == "tool" and e["tier"] == "everywhere")


def disabled_list():
    """The stored disabled ids, filtered to real disableable tools (sorted)."""
    raw = store.get_setting(SETTING_KEY)
    if not raw:
        return []
    try:
        vals = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if not isinstance(vals, list):
        return []
    return sorted({v for v in vals if isinstance(v, str) and v in DISABLEABLE_IDS})


def disabled_set():
    return set(disabled_list())


def set_disabled(ids):
    """Validate + persist the disabled tool ids. Raises ValueError on a bad id
    (unknown, a rail, or not a string) — the caller turns that into a 422."""
    if not isinstance(ids, (list, tuple)):
        raise ValueError("disabled_tools must be a list of tool ids")
    clean = set()
    for v in ids:
        if not isinstance(v, str):
            raise ValueError("disabled_tools entries must be strings")
        v = v.strip()
        if not v:
            continue
        if v in RAIL_IDS:
            raise ValueError(f"{v} is a safety rail and cannot be disabled")
        if v not in DISABLEABLE_IDS:
            raise ValueError(f"unknown tool: {v}")
        clean.add(v)
    store.set_setting(SETTING_KEY, json.dumps(sorted(clean)))
    return sorted(clean)


def filter_tools(tools, disabled=None):
    """Drop disabled tools from an offered-tools list (definitions untouched)."""
    off = disabled_set() if disabled is None else set(disabled)
    if not off:
        return list(tools or [])
    return [t for t in (tools or []) if t["function"]["name"] not in off]


def armed_tools(code_mode, all_tools, everywhere_tools, disabled=None):
    """The tool list the chat handler offers: the mode's tier minus disabled."""
    base = all_tools if code_mode else everywhere_tools
    return filter_tools(base, disabled)


def public():
    """Registry rows for the API/UI, each with its current disabled flag."""
    off = disabled_set()
    return [
        {
            "id": e["id"],
            "kind": e["kind"],
            "tier": e["tier"],
            "modes": list(e["modes"]),
            "can_disable": e["can_disable"],
            "description": e["description"],
            "disabled": e["id"] in off,
        }
        for e in TOOL_REGISTRY
    ]
