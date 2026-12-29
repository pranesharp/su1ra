# AGENTS.md — Su1ra v0.3.3

Local-first, terminal-styled desktop chat app for local inference servers (Ollama
native + any OpenAI-compatible `/v1` server: llama.cpp, LM Studio, vLLM, Strata...).
Everything runs on the user's machine: React+Vite frontend, FastAPI backend (:8000),
pywebview desktop shell (`desktop.py`). This file carries project context across
machines/sessions — keep it current. (Rebuilt 2026-10-13 from git history +
report/report/session-log.md; multi-engine sections added 2026-12-19.)

## Layout

- `backend/main.py` — all routes: chat streaming (NDJSON), strict code-mode tool
  gating, IDE `/api/run`, settings GET/PATCH, engine endpoints, ollama setup/start
- `backend/agent_loop.py` — tool dispatch + tool round loop, extracted from the
  /api/chat handler (sub-agent design Phase A, 2026-12-28; pure refactor, parent
  NDJSON/DB output byte-identical) + the `call_subagent` nested loop (Phase B,
  2026-12-28). `ToolContext` (conversation_id, model, engine, sys_prompt,
  temperature, context_length, think, tools, armed, tool_names, code_mode, plus
  Phase B: persist=True, max_rounds=MAX_TOOL_ROUNDS, depth=0),
  `execute_tool(name, arguments, ctx) -> ToolOutcome(result, result_text,
  ws_path, code)` = tier gate + the if/elif dispatch chain (no events, no DB
  writes), `run_tool_loop(ctx, working)` = async generator of the same event
  dicts the handler used to json.dumps (stream chunks, tool_start, tool, done)
  and owns the round cap, budget note, nudge, content-call heal and the
  assistant/tool DB writes (skipped when ctx.persist is False — the sub-agent
  transcript never enters the conversation DB). main.py's generator is `async
  for ev in run_tool_loop(...): yield json.dumps(ev) + "\n"` with `finally:
  await loop.aclose()` (disconnect still saves the partial assistant turn).
  Helpers moved here: format_ws/pptx/doc_result, read_document_slice,
  clean_resource_items, format_resource_request, accumulate/finalize_tool_call,
  detect_content_tool_call(text, tool_names), tool_result_text + the constants
  MAX_TOOL_ROUNDS/MAX_RESULT_CHARS/INLINE_DOC_CHARS/RAW_FETCH_CHARS/
  SUMMARIZE_INPUT_CHARS; main re-exports them (main.detect_content_tool_call is
  a wrapper over agent_loop with `_TOOL_NAMES`). Harnesses:
  `repro-agent-loop.py`, `repro-subagent.py`.
- `backend/ollama.py` — Ollama client; capability detection via /api/show;
  `friendly_load_error`; Job Object kill-on-close for spawned servers (Windows);
  child-reap by parent PID; posix killpg path
- `backend/ollama_setup.py` — first-run engine installer (download/extract/spawn);
  close mkstemp fds immediately (WinError 32), sweep stale `*.download`, 90s
  no-data stall watchdog
- `backend/puller.py` — model-pull proxy (NDJSON progress, cancel, disk-space guard)
- `backend/workspace.py` — code-mode file tools; boundary = workspace root
  (default `~/Documents/su1ra_projects`); `safe_join` (resolve + symlinks) or deny;
  ls/read/write/edit/mkdir; **deliberately NO delete/rename tool — the model creates,
  the user deletes**
- `backend/tool_registry.py` — built-in tool registry + `disabled_tools` setting
  (Extensions manager Phase 0, 2026-12-28): `TOOL_REGISTRY` rows (id, kind
  tool|rail, tier everywhere|build|rail, modes, can_disable, description);
  `everywhere_ids()` is the ONE tier table (`main._EVERYWHERE` derives from it);
  `disabled_list()`/`set_disabled()` (validates — unknown ids + safety rails
  raise ValueError → 422); `armed_tools(code_mode, TOOLS, EVERYWHERE_TOOLS)` =
  the mode's tier minus disabled; `public()` for the API. Rails
  (workspace_boundary, no_delete_rule, tier_gate, ssrf_guard, sandbox_default)
  are can_disable=False and rejected by validation. Empty setting = today's
  behavior exactly.
- `backend/diffusion.py` — diffusion server integration Phase 0 (2026-12-28):
  `diffusion_profiles` validation/load/resolve/text/inject (mirrors the
  sub-agent profile helpers) + the `openai_images` adapter (`POST
  {base_url}/images/generations` with `response_format=b64_json` → bytes;
  180s timeout, 20 MB cap, size 64–2048, steps 1–100, cfg 0–30, prompt 4000
  chars; PNG/JPEG/WEBP/GIF/BMP sniff + PNG dims). `a1111`/`comfy` kinds
  validate but raise a clear "not implemented yet" error (Phase 1/2).
  `probe(kind, base_url, model, api_key)` = cheap GET reachability probe
  behind `POST /api/diffusion/test` (5s timeout, never a generation):
  openai_images GETs `{base}/models` (Bearer key if given; 404/405 falls back
  to GET `{base}`), a1111 GETs `/sdapi/v1/sd-models`, comfy GETs
  `/system_stats`; returns `{ok, status, detail}` (detail names the endpoint,
  model count + found/not listed, and the honest Phase 1/2 note for a1111/
  comfy). `clean_probe_target` validates kind + http(s) base_url → 422.
  Harness: `report/report/repro-diffusion.py`.
- `backend/vram.py` — VRAM-aware orchestrator eviction (2026-12-29): settings
  `evict_orchestrator` (auto|always|never) + `vram_budget_mb` (0 = nvidia-smi
  total − 1 GB), `decide()` table, `is_local_url`/`engine_is_local`,
  `orchestrator_size_mb` (GGUF size), `evict()` (engine.unload else
  ollama.unload_model) and the `evict_for_diffusion` / `evict_for_subagent`
  wrappers used by agent_loop. Harness: `report/report/repro-vram-evict.py`.
- `backend/runner.py` — tool-run executor (30s timeout, 2000-line/1MB caps); also owns
  the ONE python resolver `python_exe()` (main.py's editor `python_exe` is a thin
  alias) + `child_spawn_kwargs()` (CREATE_NO_WINDOW on nt) — use both for any child spawn
- `backend/sandbox.py` — sandbox wrappers for tool runs: `wrap()` = bubblewrap
  (Linux, unchanged); `wsl_probe()`/`wsl_wrap()`/`win_to_wsl()` = WSL backend for
  Windows (bwrap inside the WSL distro; model code rides STDIN, never argv)
- `backend/ptyrunner.py` — real PTY for the IDE output terminal
- `backend/engines/` — provider abstraction (2026-12-10): `base.py` (Engine ABC,
  chunk contract, NotSupportedError verb defaults), `ollama_native.py` (delegates
  to ollama.py), `openai_compat.py` (ONE adapter for every /v1 server: reasoning +
  inline <think> deltas, tool-call fragments, 429/503 busy retry, usage->stats),
  `registry.py` (`provider` setting = ollama | openai_compat; per-chat
  conversations.provider/provider_base_url pin a chat). NOTE: `engine` settings
  key REMAINS the Ollama device selector (auto|cpu|gpu + engine_vulkan/engine_igpu).
  `compat_max_tokens` is live: 0 = omit max_tokens on the wire, >0 = send it.
- `backend/launch_profiles.py` — GUI launch profiles (2026-12-10): llamacpp preset
  (finds llama-server, scans ~/models · ~/Downloads · ~/.cache/llama.cpp for
  GGUFs, free-port picker, ctx fixed at launch), lmstudio preset (`lms server
  start`, fire-and-forget), custom user profiles (settings `launch_profiles` =
  [{name, command, cwd, url}], `{port}` gets a free port). Spawned servers:
  atexit kill-on-close, /eject stops them, user-started servers never touched;
  pidfiles + `_reclaim_stale()` reclaim our previous-session server, adopt-if-
  answering before spawning, URL saved unconditionally on spawn. Routes:
  GET /api/provider/launch/options, POST /api/provider/launch (worker thread),
  /api/provider/launch/stop. Aux GGUF + engram + context labels: see "/build
  mode + workspace" below.
- `backend/updates.py` — in-app update check against GitHub Releases (2026-12-19):
  `APP_VERSION` constant (0.3.3), `GET /api/update/check` (1h cache, never raises),
  compares tag + release asset `updated_at` against the local build stamp
  (`{userappdata}\su1ra\build-stamp`, written by the installer `[Code]`
  `ssPostInstall`; dev = newest source mtime) → `newer_build` for same-version
  rebuilds. App.jsx shows a dismissible banner keyed on `latest@updated_at`.
  **Installer stamp fix (2026-12-20, commit `3408820`):** the `[Code]` writer
  used a `GetSystemTime@kernel32.dll` import with a 7-var signature that Inno's
  Pascal Script marshalled wrong → access violation at `ssPostInstall` (setup
  crash dialog). Now `GetDateTimeString('yyyy-mm-dd hh:nn:ss','-',':')` (local
  time) minus a hand-declared `TTimeZoneInfo`/`GetTimeZoneInformation` UTC
  offset, written via `SaveStringToFile`; verified silent install + stamp ==
  UTC now. Rebuilt installer SHA256 `089b1e5e...`.
  **Installer download (2026-12-29):** the banner's `[ download update ]` used
  to `window.open(url,'_blank')`, which the pywebview shell routes into the
  in-app browser pane — github.com sends X-Frame-Options, so the pane was
  blank white. Now `POST /api/update/download` (body `{url}` optional; empty =
  the cached `check()` url) → `updates.download(url, dest_dir=None)` streams
  the asset with httpx (`follow_redirects`, 300s timeout, 200 MB cap) into
  `~/Downloads/Su1ra-setup-x64.exe` (`-2`, `-3`… when taken) and returns
  `{ok, path, bytes, filename}` or `{ok: false, error}` — never raises.
  `clean_download_url` refuses non-https and any host that is not
  github.com/githubusercontent.com (lookalike `github.com.evil.example` too);
  a non-`.exe` url (the release-page fallback) is refused with a "no installer
  asset" error instead of saving HTML as an .exe. Frontend:
  `api.downloadUpdate(url)` → App.jsx `runUpdateDownload` with `updateDl`
  `{busy, msg}` state — button shows `[ downloading… ]` + disabled, then
  `// saved to <path>` (`.nudge-msg`) or the error inline; `[ dismiss ]`
  unchanged. Banner layout: `.nudge-row .prompt-note` = `flex: 1 1 auto;
  min-width: 0; margin: 0`, buttons `flex: 0 0 auto; white-space: nowrap`, and
  `.nudge-bar` gained a bottom border + faint background so it reads as a strip
  (applies to the context-warn banner too). Harness `repro-update-check.py`
  gained the url guard, the streaming download (fake httpx client, `-2` suffix,
  500/oversize/empty/non-exe/foreign-host), the route wiring and frontend
  source checks.
- `backend/engine_installer.py` — one-click llama.cpp installer (2026-12-10):
  detect_gpu() picks cuda/vulkan/cpu, downloads the newest ggml-org/llama.cpp
  asset into DATA_DIR/bin, unpacks, runs `llama-server --version` as the gate.
  **Install-plan fix (2026-12-20, commit `dadaf05`):** `GET
  /api/provider/launch/options` only attached `install` when `opts.get("llamacpp")`
  was falsy — but `options()` always returns a `llamacpp` dict (`binary: None`
  on a fresh machine), so the plan was never sent and `LlamaCppInstall`'s
  `disabled={busy || !plan}` stayed disabled forever. Now attaches `install`
  whenever the binary is missing, with a try/except CPU fallback.
- `backend/store.py` — SQLite; `PROMPT_FILENAME = "sysp.txt"` seeds
  `default_system_prompt` (with `default_system_prompt_bundled` guard so replacing
  sysp.txt re-seeds without wiping chats); `DATA_DIR` frozen-mode aware
- `frontend/src/App.jsx` — command console, mode/loadout state, stream routing
  (streamTargetRef — deltas target the streaming assistant BY ID; onTool attaches
  by role), background model eviction (`unloadInBackground`)
- `frontend/src/components/` — ChatView (markdown+math, user msg copy/edit/redo),
  EditorPane (CodeMirror 6 buffer + xterm output; was IdePane), ArtifactPane (sandboxed iframe; shows file path in workspace
  mode), ModelHub (catalog), EngineIntro (first-run engine picker — 4 chat cards:
  Ollama / llama.cpp / LM Studio / custom server, plus a full-view-only
  "image & video engines" section with 3 diffusion cards (OpenAI-compatible
  images / AUTOMATIC1111-Forge / ComfyUI) that save a diffusion profile via
  onAddDiffusionProfile; also rendered compact in SettingsModal's provider
  panel, where the diffusion section is hidden), OllamaSetup (first-run callout + troubleshooting
  bridge), SettingsModal (autosave), ExtensionsModal (Extensions manager —
  Built-ins tab live, Tools/MCP/Skills placeholders; reachable from Settings'
  `[ extensions ]` button and `/ext`), TitleBar (floating window controls — auto-hides
  without js_api), theme.js
- `frontend/src/clip.js` — clipboard helper (navigator.clipboard → textarea fallback)
- `sysp.txt` — BUNDLED artifact-generation system prompt ("The Editorialist-Engineer").
  SACRED: do not rewrite. Code-mode file-workflow rules live in the appended backend
  directive, never in sysp.txt.
- `frontend/dist/` is NOT committed — build before `desktop.py` after a fresh clone

## Modes & loadouts (core V2 concept)

- **casual** vs **build** mode. Per-mode loadout: model, context length, think
  on/off, system prompt (build mode appends the file-workflow directive).
- **Think levels (2026-10-19):** `off|low|med|high|ultra` replaces the on/off toggle.
  Canonical stored values = Ollama's `off/low/medium/high/on` (ultra = on, uncapped; per-chat
  `auto` = null → mode default). Canonicalization: `store.THINK_ALIASES` (med/ultra/max/
  true/false/0/1); `ollama.normalize_think_param` maps off→false, on/ultra→true,
  low/med/medium/high→the level string. Only level-aware templates (gpt-oss family)
  actually budget reasoning — a bool-only template (qwen3 family, `{{ if .Think }}`)
  treats the string as truthy = plain on, so `/think off` is the only real ctx lever
  there. Per-mode defaults: `loadout_casual_think` ('' → off) and NEW
  `loadout_code_think` ('' → med — was hardcoded think-on in build). SettingsModal
  renders a 5-button ladder per mode (`ThinkLadder`); bare `/think` prints the whole
  ladder with ▸ on the current level; `/think <level>` persists per-chat (or the
  CURRENT mode's loadout default when no chat is open). Header + /modes show the
  pretty label (med/ultra). Harness `report/report/repro-think-levels.py`.
- **Prompt-based effort levels (2026-10-19 later — the bool-only lever):** since
  Ollama's own Qwen3.8 renderer implements tiers as system-prompt GUIDANCE
  (model/renderers/qwen35.go "Reasoning effort is set to…"), main.py does the same
  for low/high: `apply_think_effort(sys_prompt, think)` (pure, unit-tested) appends
  `THINK_EFFORT_PROMPTS[level]` at the END of the assembled sys_prompt — BOTH modes
  (casual's guidance line may be the whole system prompt), after the build directive.
  medium = model default and ultra = uncapped → deliberately NO injection (matches
  Ollama); junk think values degrade to no injection. `/api/show` exposes no thinking
  controls, so there's no level-awareness probe — on a real level-aware model the
  renderer's line and ours coexist (harmless redundancy). LIVE-VERIFIED on
  ornith-1.5:9b (bool-only): palindrome task, think:true, same num_predict — without
  guidance 1855 thinking chars, with the low line 116 (−94%), answer still correct.
- **History think-strip (2026-10-19, the ctx fix):** `build_history` (main.py) strips
  the LEADING `<think>…</think>` block from assistant rows before sending —
  `THINK_STRIP_RE` (anchored `^\s*<think`, lazy to `</think>` or `\Z`, so an unclosed
  tail from a dead stream also drops, and a literal `<think>` inside code the model
  wrote mid-answer survives). DB/display/export keep the full text; the tool loop's
  in-memory `working` list keeps the CURRENT request's round reasoning. History scope
  was already per-conversation — the strip stops reasoning accumulating WITHIN a chat.
- **System prompts are per-mode (2026-10-15):** build default = sysp.txt seed
  (`default_system_prompt`); casual default = `default_system_prompt_casual`
  (ships EMPTY — user's choice). Resolution: per-chat override → else mode
  default; empty = no system role sent. SettingsModal is mode-aware (mode prop)
  and saves with `systemPromptScope` 'default'|'chat' — default edits never
  re-stamp the open chat. NEVER stamp a global default into a new conversation's
  `system_prompt` at create time (that was the leak; one-time normalization
  `perchat_sysp_norm` cleared old stamps, customs survive).
- **Mode is persisted per conversation** (`conversations.code_mode`, 0/1):
  createConversation passes it (birth mode). **Mode switch = new chat**:
  `/build` (both toggle directions) and `/casual` call `startModeChat` — a
  fresh chat on the new desk; the chat being left keeps its mode/history
  (an EMPTY chat with zero messages is retagged + reused instead). **Opening
  a chat follows the chat** — `selectConversation` flips codeArmed + picker/
  new-chat defaults to its mode's loadout (light switch: no settings rewrite,
  no forced IDE). `/chats` renders TWO columns (BUILD left, CASUAL right)
  from `code_mode`; ordinals stay global for `/chats <n|id>`.
- **Naming (2026-10-13):** the mode the user sees is **build** (`/build`) — renamed
  from "code" because it covers decks/docs/sheets/SVGs, not just code. INTERNAL
  identifiers keep the old names on purpose (no DB/API migration): API field
  `code_mode`, settings keys `loadout_code_model`/`loadout_code_ctx`, JS
  `codeArmed`/`codeMode`/`leaveCodeMode`. `/code` still works as a hidden alias
  (handled in the same App.jsx branch, not listed in COMMANDS).
- `/modes` prints mode + effective model + ctx/think/tools/sysprompt/engine.
  Header shows `· casual/build · model: ... · think: ...`.
- Startup boots to a fresh **casual** desk (no chat auto-opened; history in /chats).
- Switching modes unloads the other loadout's resident model via
  `POST /api/models/unload` (keep_alive: 0) — **fire-and-forget in background**
  (`unloadInBackground`), only when models differ, never on /newchat/boot.
  Optimistic UI first (mode switch must never await eviction).
- `/casual` exits build mode (shared `leaveCodeMode` path).

## /build mode + workspace

- Tools offered ONLY when `body.tools and body.code_mode` — **strict server-side
  gating**; the old ```python auto-arm in casual was removed.
- **Off-template tool-call healing (2026-10-17):** small models sometimes break their own
  tool-call template and leak raw tokens as content (`<|tool_call|>call:read_document[doc:1]
  <|tool_response>`) — Ollama parses no tool_calls, the old content-fallback only accepted
  bare JSON, so the turn ended as garbage and the model waited forever for a tool response
  that never came. `detect_content_tool_call` now strips the leaked tokens/think markers and
  heals `call:NAME[k:v]` / `NAME({json})` / `NAME(k=v)` shapes (NAME must be a real tool;
  last match wins) so the tool runs and the loop continues.
- **request_resources (2026-10-17, 7th tool):** build-mode RAG loop — when the model
  needs authoritative ground truth (exact API signatures/types/flags, format specs,
  protocol details) it calls `request_resources` (items: topic/why/search_hint;
  normalize-don't-reject, clamp 10), the backend records a pending request, and the tool
  result teaches STOP-AND-WAIT. The user answers via the **resource cart** (see /web
  section); pages arrive as `kind="document"` attachments (`meta.source="context_resource"`)
  on a synthetic user message, so the EXISTING [doc N] labeling + `read_document` +
  `attach_to_message` all apply unchanged. `GET /api/context/resource-request?conversation_id=`
  = poll target; `POST /api/context/cart/send` = deliver (items[] raw|summarize + optional
  base64 image items; summarize = one-shot non-streaming `{ollama}/api/chat` on the
  conversation's model, falls back to raw on ANY failure; per-item errors never fail the
  batch; raw cap 150k; empty items = Skip). Directive gains a REFERENCE DISCIPLINE
  paragraph (build mode only; sysp.txt untouched). Harness:
  `report/report/repro-resource-cart.py` (30 checks, temp APPDATA).
- **Attachment numbering is per-CONVERSATION (2026-10-17 fix):** `attach_to_message`
  seeds per-kind counters from `MAX(idx)` of linked rows (`store.max_attachment_idx`) and
  the chat handler's label math uses the same base — a second doc/image batch in one chat
  CONTINUES at [doc N+1] (per-message restart used to collide with read_document's
  conversation-wide numbering). `get_attachments_for_conversation` orders linked rows
  (idx>0) first, pending (idx=0) last, so read_document's doc N == the labeled [doc N].
- **call_subagent (Phase B, 2026-12-28 — 18th tool, everywhere tier):** delegate a
  focused self-contained sub-task to a fresh sub-agent. `run_subagent(arguments,
  ctx, result_box)` (agent_loop.py) is an async generator that drives a NESTED
  `run_tool_loop` on a fresh `working` list (`[{"role":"user","content":"Task:
  ..."}]` — it never sees the parent chat), a resolved sub-agent model
  (Phase C: per-call `model` arg > `subagent_model` setting > parent model),
  a resolved engine (`subagent_base_url` set → `engine_registry.get_engine(
  provider="openai_compat", base_url=..., api_key=compat_api_key)`; empty →
  parent's engine), a short focused system prompt (+ Workspace ROOT/PROJECT
  when ws tools are in the subset), think resolved per-call `think` arg >
  `subagent_think` setting > false (canonicalized via store.normalize_think →
  ollama.normalize_think_param), `persist=False` (no assistant/tool rows —
  only the parent's single tool row), `max_rounds` default 3 / hard cap 5,
  `timeout_s` default 120 / cap 300 (asyncio.wait_for-style deadline over a
  queue fed by a driver task; timeout cancels the nested loop). Tool subset =
  parent `armed` ∩ mode set − `{call_subagent, ws_cd, request_resources}` −
  `disabled_tools`: `mode:"read"` (default) = ws_ls/ws_read/read_document/
  web_search/fetch_url/run_python/run_shell/get_datetime; `mode:"build"` (only
  when the parent is in build mode, else refused) adds ws_write/ws_edit/
  ws_mkdir/build_*. ws_cd is excluded (mutates the global active_project),
  request_resources is excluded (parks the turn for the user), call_subagent is
  excluded (recursion impossible by construction + a depth>=1 guard). Workspace
  boundary / sandbox / no-delete hold because it reuses `execute_tool`.
  Result text (the parent's tool row): `[subagent · <resolved model> · N rounds · M tool
  calls]` + optional `[timed out after Ns ...]` / `[subagent error: ...]` + final
  answer + `[trace: ws_ls(".") ok; ws_read("a.py") 4.2kb; run_python exit 0]`,
  capped at 8000 chars (answer trimmed first; trace cap 1200). Rounds are
  counted by a `_CountingEngine` proxy (one stream_chat call = one round).
  NDJSON events (parent loop drives the generator so they stream live):
  `subagent_start {id, model, profile, task}`, `subagent_tool {id, name, summary}`,
  `subagent_done {id, rounds, tool_calls, status}`; the sub-agent's own stream
  chunks are consumed inside `run_subagent` and NEVER leak into the parent
  stream. api.js ignores the subagent_* keys (no crash); ChatView renders the
  tool row as a collapsible `SubagentBlock` card (header · answer · trace).
  Cancel: closing the parent generator cancels the driver task and the nested
  loop; nothing is saved for the sub-agent. Phase C settings (SettingsUpdate +
  GET/PATCH /api/settings + App.jsx state/saveSettings + SettingsModal
  "Sub-agents" section): `subagent_model` (empty = parent; stripped, 200-char
  cap), `subagent_think` (canonical off/low/medium/high/on via
  store.normalize_think, empty = off), `subagent_base_url` (http(s) URL or
  empty; reuses `compat_api_key`). Resolution helpers in agent_loop.py:
  resolve_subagent_model / resolve_subagent_think / resolve_subagent_engine.
  **Phase D — sub-agent profiles (2026-12-28):** setting `subagent_profiles` =
  JSON list of `{label, model, base_url, think, description}` (max 20; label
  required, stripped, 40-char cap, unique case-insensitive; model 200 cap;
  base_url http(s) or empty; think canonical via store.normalize_think or
  empty; description 200 cap). Validated by `agent_loop.clean_subagent_profiles`
  (PATCH 422 on violation), read by `load_subagent_profiles()` (junk degrades
  to []). `call_subagent` gains an optional `profile` arg (label,
  case-insensitive); resolution order: per-call `profile` > per-call `model` >
  profile model > `subagent_model` setting > parent model; think: per-call
  `think` > profile think > `subagent_think` setting > false; engine: profile
  `base_url` > `subagent_base_url` setting > parent engine (non-empty base_url
  → OpenAICompat via engine_registry.get_engine, reuses compat_api_key).
  Unknown profile label → rejected tool result listing available labels.
  Orchestrator visibility: `subagent_profiles_text()` renders one line per
  profile (label — description · model · server · think);
  `inject_subagent_profiles(tools)` returns a COPY of the request's tool list
  with that text appended to the call_subagent description (TOOLS itself is
  never mutated), and the build directive's subagent_note carries the same
  listing. Result header shows the profile: `[subagent · Cyber · <model> · N
  rounds · M tool calls]`; `subagent_start` carries `profile`. SettingsModal
  "Sub-agent profiles" section below the sub-agent chooser: `[ + add sub-agent
  profile ]` button adds a row (label, description, server select = parent /
  Ollama / launch profile / custom URL, model input + installed-model picker,
  ThinkLadder, `[ remove ]`); text debounced, selects/think/add/remove
  commitNow. App.jsx `subagent.profiles` state + `subagentProfiles` saveSettings
  payload. Harness: `repro-subagent.py` Phase D checks.
  Multiple call_subagent calls in one round still run SEQUENTIALLY — the
  distinct-engine asyncio.gather/Semaphore(2) concurrency is NOT implemented.
  NOT yet: distinct-engine parallel sub-agents, streaming sub-agent card,
  background tasks.
- 6 workspace tools registered (ws_ls/ws_read/ws_write/ws_edit/ws_mkdir/ws_cd);
  `run_python` cwd = active project dir.
- **Project rule (2026-10-13):** the model starts every new project in a NEW
  folder via `ws_cd <name>` (mkdir-if-missing + switch in one call) — it never
  writes into the workspace root or silently reuses the active project.
  `active_project` is a global setting, so a model-driven ws_cd switches it
  for the whole app; the frontend header syncs from the ws_cd tool event.
- `build_pptx` tool (added 2026-10-13, `backend/pptx_builder.py`): model sends a
  JSON outline (filename/theme/slides), the BACKEND renders the .pptx — the model
  never touches coordinates. Writes `<stem>.pptx` + `<stem>.preview.html` (a
  self-contained slide player) into the project dir; same filename = regenerate
  in place (that IS the revision loop). The tool event reports the player html
  as `path`, so the frontend artifact bridge opens it in the preview pane.
  One theme/layout dict feeds BOTH the pptx and the player (preview px = slide
  pt, 960x540 stage = 13.333x7.5in at 72px/in) — keep them in sync there.
  Runs in-process (like ws_* tools), not through run_python — no sandbox
  involved. Outline errors raise `OutlineError` → tool text tells the model
  how to fix. `run_python` remains the escape hatch for exotic pptx needs.
- Auto-context injection: live project listing (60 cap) as a TRAILING `[context
  note]` message after the newest outgoing message every build turn (was: appended
  to sys_prompt — which sits at the TOP of the payload, so every ws_write's size
  change busted llama-server's KV prefix slot and forced a full history re-prefill
  at the iGPU's ~214 tok/s: measured 14.8s TTFT vs 0.61s cache-hit on the same
  3032-token prompt, 2026-10-19). The system prompt is now byte-stable per mode —
  only a stable `listing_note` pointer remains in the directive; the no-project
  /mkdir+/cd guidance still injects into sys_prompt (rare, once per project start).
  Tail message is request-only (never the DB); the tool loop re-copies `history`
  per round so the note rides at a prefix-stable position. Best-effort, never
  breaks the turn.
- **llama.cpp aux GGUF (2026-12-19, commit 5d04a4c):** `launch_profiles._gguf_kind`
  classifies model|mmproj|mtp; `find_ggufs()` lists MODEL files only;
  `detect_aux(model)` scans the model's own directory and ranks by stem-token
  overlap (exact stem > shared tokens > lone candidate). Launch appends
  `--mmproj <path>` and `--spec-type draft-mtp --spec-draft-model <path>`
  when detected and the toggle is on — settings `launch_llamacpp_mmproj` /
  `launch_llamacpp_mtp` (default ON, absent = enabled), exposed per-model in
  `options().llamacpp.aux` + the two flags, rendered as toggles in
  SettingsModal under the llama.cpp launcher. Harness:
  report/report/repro-llamacpp-aux.py (22 checks).
- **Context labels (2026-12-19, commit b5c1e4a):** `server_context` =
  llama.cpp /props n_ctx (launch `-c`, e.g. 8192) vs `max_context` = the
  model's TRAINED window from the GGUF header `<arch>.context_length`
  (`gguf_context_length()`, e.g. 131072; /v1/models fallback for other
  servers). `/api/model/ctx` + `/api/model/caps` return both; SettingsModal
  shows "trained 128k" + a separate "// server context: 8k (llama.cpp -c …)"
  line and warns only above the trained window. `registry.reset_cache()` on
  compat_max_tokens PATCH + `get_engine()` re-syncs `max_tokens_default` —
  a stale 512 cap used to survive a settings change (gemma truncated at
  exactly 512 tokens); 0 = omit max_tokens on the wire.
- **Qwen4 Engram lazy-load (2026-12-19, commit 5243e79):** `engram_info(model)`
  reads the GGUF header (`_gguf_kv`): `general.architecture` starting `qwen4` OR
  a `per_layer_token_embd` tensor → `{detected, arch, table_gib}` (table_gib is
  a rough hint). Launch appends `--load-mode mmap --lazy-mode on` when detected
  and the toggle is on (settings `launch_llamacpp_engram`, default ON, absent =
  enabled); result carries `aux.engram = "lazy"`. SettingsModal shows
  `engram — <arch> · ~<n> GiB (stream from disk)` + checkbox, disabled when none
  detected. NOT yet tested against a real Qwen4 GGUF; flags verified in the
  user's `llama-server --help` only. Same adoption caveat as aux.
- **Context-note rule (2026-12-19, commit 5d04a4c):** `CONTEXT_NOTE_RULE`
  (main.py) is appended to the system prompt in BOTH modes — the trailing
  `[context note — auto-attached by the system…]` / `[system note — not from
  the user…]` messages are metadata, never user input; the model must not
  mention/quote/acknowledge them (a casual "Hello" used to come back as
  "How can I help you with your project?"). The OS-clock tail is BUILD-mode
  only — casual has no other trailing message, so the note was read as user
  input; `get_datetime` stays everywhere-tier. Harness:
  report/report/repro-context-note.py (9 checks).
- `/mkdir <name>` + `/cd <name>` commands; `workspace_root` + `active_project` in
  settings GET/PATCH with validation; `/api/workspace/mkdir|read|ls`.
- **New chats start at the workspace root (2026-10-17):** `newChat()`/`startModeChat`
  (both branches) reset `active_project` to '' first — a fresh chat never begins inside
  the last project; the model re-derives /mkdir+/cd guidance. Opening an OLD chat does
  NOT touch the project.
- **/logsave [md|json|txt] (2026-10-17):** `POST /api/conversations/{id}/export` writes
  `<workspace_root>/su1ra-logs/<title>-<stamp>.<ext>` — md: `## USER/ASSISTANT/TOOL #n`
  + thinking as a highlighted `> **◈ thinking**` quote; json: per-message `thinking`
  field; txt: ~~~~ thinking/answer ~~~~ sections. User-facing command; the model never
  calls it.
- Model `.html` writes/edits in workspace mode auto-open/refresh the artifact
  preview with a `// preview:` line.
- Out-of-bounds ops = hard deny + the model explains in text. Approval popup is a
  parked v2 idea.

## Extensions manager — Phase 0 built-ins (2026-12-28)

- **Built-ins tab** (`ExtensionsModal.jsx`, reachable from Settings' `[ extensions ]`
  button and the new `/ext` command; `/ext` is gated on boot like `/settings`).
  Four tabs: built-ins (live), tools / mcp / skills (placeholders for Phases 1-3).
  Built-ins lists every registry row grouped by tier (casual+build read/compute,
  build-only workspace+builders) with a checkbox toggle, plus the locked
  "always on — safety rails" list. Toggle = immediate PATCH `disabled_tools`
  (optimistic UI, reverts + `// save failed` on error; `// autosaved` state).
- **Registry** (`backend/tool_registry.py`): the metadata table for the 18 built-in
  tools + 5 rails. `main.py` keeps `TOOLS` (definitions) and the same
  `EVERYWHERE_TOOLS` / `_TOOL_NAMES` shapes; `_EVERYWHERE` now derives from
  `tool_registry.everywhere_ids()` (single tier source). `can_disable=False` on
  the rails — `set_disabled` rejects them (422), as it does unknown ids and
  non-lists.
- **Setting**: `disabled_tools` = JSON array of tool ids (store key of the same
  name). GET `/api/settings` returns the list; PATCH accepts it (validated);
  `GET /api/extensions/builtins` returns `{builtins: [...with disabled flag],
  disabled: [...]}` for the modal.
- **Filter**: the chat handler arms `tool_registry.armed_tools(body.code_mode,
  TOOLS, EVERYWHERE_TOOLS) or None` — the mode's tier minus disabled. Empty
  result → `tools = None` (no tools array, no guidance).
- **Prompt guidance derives from the SAME armed set** (both modes): casual
  guidance names only armed compute/web/doc/datetime tools and drops the
  "call web_search FIRST" / "RUN IT" lines when those tools are off; the build
  directive only emits FILE-FIRST (needs ws_write), ws_rules sentences for the
  armed ws_* tools, REFERENCE DISCIPLINE (needs request_resources), the builder
  paragraph for armed builders, listing_note (ws_read/ws_ls), the no-active-
  project note (ws_cd), the listing tail hint, and the clock-tail get_datetime/
  run_python hint. With nothing disabled the text is the same as before.
- **Tier gate**: a model calling a disabled tool gets
  `[<name> is disabled (Extensions → Built-ins)…]` (not executed); the casual
  mode refusal is unchanged for build-only tools. The unknown-tool fallback
  lists the armed names instead of a hardcoded list.
- **NOT disableable** (rails, locked in UI + 422 in API): workspace boundary,
  no-delete rule, tier gate, SSRF guard, sandbox default.
- **Not in Phase 0 (later phases):** custom tools (Phase 1), MCP client
  (Phase 2), skills packs + `/skill` (Phase 3), import/export + per-chat scoping
  + approval prompts (Phase 4), and the non-tool feature toggles (auto-context
  listing note, auto-title, sysmon, /web pane, editor pane, update check).
- Harness: `report/report/repro-extensions-builtins.py` (46 checks: registry
  integrity, settings round-trip + 422s, filter + guidance in both modes, tier
  gate refusal, builtins endpoint).

## Diffusion server integration — Phase 0 (2026-12-28)

- **Setting `diffusion_profiles`** = JSON list of `{label, kind, base_url,
  model, workflow, api_key, description}` (max 20; label required, 40 chars,
  unique case-insensitive; kind ∈ `openai_images | a1111 | comfy`; base_url
  http(s) or empty — an empty one fails at call time with a teaching error;
  model 200, workflow 20000, api_key 500, description 200). Validated by
  `diffusion.clean_diffusion_profiles` (PATCH 422 on violation); GET
  `/api/settings` returns the cleaned list (api_key IS echoed — local app);
  corrupt setting degrades to []. SettingsModal has a "Diffusion profiles —
  generate_image" section below the sub-agent profiles (label, description,
  kind select, base_url, model, api_key; `validDiffProfiles` filters
  label-less drafts out of every commit, same rule as subagent profiles).
- **Tool `generate_image(prompt, negative_prompt?, width?, height?, steps?,
  cfg?, seed?, profile?)`** — tier everywhere, can_disable True (registry row
  + TOOLS schema + `agent_loop._generate_image` branch). `profile` is
  case-insensitive; with no arg a single profile is auto-picked, several
  require the arg, unknown/none → teaching error listing labels. Phase 1 args
  (`reference`, `strength`, `mask`, `save_to`) are rejected clearly, not
  ignored. `inject_diffusion_profiles` appends the profile listing to the
  tool description (a copy — TOOLS never mutated); the casual guidance names
  generate_image only when armed; the build directive carries the image note
  + listing. Only `openai_images` is implemented (POST
  `{base_url}/images/generations`, `n=1`, `response_format=b64_json`, optional
  model/negative_prompt/steps/cfg_scale/seed, Authorization Bearer from the
  profile api_key); a1111/comfy raise "only 'openai_images' is implemented".
  No model-supplied URL ever reaches the network — only the profile base_url.
- **Saving (casual, Phase 0):** result bytes → `main._store_attachment`
  (lazy import from agent_loop) → `DATA_DIR/attachments`, kind=image,
  filename `generated-<n><ext>` (n = next conversation image number,
  collision suffix `-2`…). `run_tool_loop` links the attachment to the tool
  row via `attach_to_message` so `[image N]` in the result text is the real
  per-conversation idx. Result string: `[image ok] generated-1.png · WxH ·
  Ns · seed N · [image N]` + `![generated-1.png](/api/attachments/<id>)` —
  never base64. Events: tool_start/tool + `image_start`/`image_done` (see
  "Image generation events" below).
- **Frontend:** ChatView `ImageBlock` (tool rows starting `[image ok]`:
  thumbnail + header + `[ open ]` / `[ download ]`) and a react-markdown `img`
  override that renders `/api/attachments/*` as `ChatImage` (click → artifact
  pane via a tiny html doc wrapping the URL; download via anchor). CSS in
  index.css (`.image-block*`, `.chat-img*`). App.jsx `diffusion.profiles`
  state + `diffusion_profiles` saveSettings payload.
- **Startup diffusion engine cards (2026-12-28):** `EngineIntro.jsx` renders a
  second `image & video engines` section below the chat engine cards in the
  full first-run view only (`!compact` — the SettingsModal compact copy hides
  it; SettingsModal already has the full Diffusion profiles editor). Three
  cards mirror the chat card styling (`DIFFUSION_ENGINES`): OpenAI-compatible
  images (tag `lightest`, image-only, works today, default label `Local
  images`, url `http://127.0.0.1:8080/v1`), AUTOMATIC1111 / Forge (tag
  `classic local SD`, image-only txt2img/img2img/inpaint, adapter Phase 1,
  default `Local SD`, `:7860`), ComfyUI (tag `images + video`, node-graph
  workflows, heavier, adapter Phase 2, default `ComfyUI`, `:8188`). Clicking a
  card opens an inline mini-form (label, base_url, model) prefilled from the
  card; `[ add profile ]` calls `onAddDiffusionProfile` (App.jsx
  `addDiffusionProfile` → `saveSettings({diffusionProfiles: [...existing,
  profile]})` → PATCH `/api/settings`; 422 throws and the card shows the
  message). Client-side checks: non-empty label, http(s) base_url, duplicate
  label (case-insensitive) → inline error. After saving, the panel confirms
  (openai_images: "generate_image can use it now"; a1111/comfy: "saved; the
  <kind> adapter lands in Phase 1/2") and a `// configured: Label (kind) · ...`
  line lists the saved profiles. Props flow App.jsx → ChatView →
  EngineIntro (`diffusionProfiles`, `onAddDiffusionProfile`). CSS:
  `.engine-diffusion` (dashed top rule). Verified headless Edge CDP (15
  checks: cards render, prefills, 3 profiles PATCHed with correct kinds/urls/
  model, duplicate inline error).
- **`[ test ]` probe button (2026-12-28):** the shared diffusion card form
  has a `[ test ]` ghost button next to `[ add profile ]` (disabled while
  testing or when base_url is empty) → `POST /api/diffusion/test` with
  `{kind, base_url, model}` → inline `// reachable: <detail>` or
  `// unreachable: <detail>` (422s show in the error line). Works for all
  three cards; a1111/comfy probes say reachable + "adapter lands in Phase
  1/2 (generate_image not wired yet)". The probe never POSTs a generation
  and contacts only the form's base_url (same trust model as the adapter).
- **NOT in Phase 0 (Phase 1/2/3):** a1111 adapter, reference/strength/mask
  (img2img/inpaint), `workspace.write_bytes` + `save_to`, `/api/workspace/raw`
  + preview base-href, build-mode auto-save to `assets/` + attach,
  `build_pptx` image use, comfy workflow adapter, `generate_video`, gallery
  strip, mask-drawing UI, custom HTTP-template kind. No real diffusion server
  was tested — the adapter was verified against a stub HTTP server only.
- Harness: `report/report/repro-diffusion.py` (120 checks: registry/schema,
  profile 422s + caps + round-trip, inject/resolve, adapter vs a local stub
  server incl. 500/non-JSON/url/non-image/oversize/timeout/unreachable,
  execute_tool e2e + clamps + Phase 1 rejections, run_tool_loop two-image
  numbering + attachment linking, /api/chat wire guidance + disabled,
  /api/diffusion/test probe (ok/fallback/500/non-JSON/unreachable/a1111/
  comfy/422s), frontend source + built-bundle checks).

## VRAM-aware orchestrator eviction (2026-12-29)

- **`backend/vram.py`** (new): the eviction decision + the unload call, reused by
  `agent_loop._generate_image` and `run_subagent`. Settings `evict_orchestrator`
  = `auto | always | never` (default `auto`, `clean_evict_mode` → 422 on junk,
  junk setting degrades to auto) and `vram_budget_mb` (0/absent = auto-detect
  total VRAM from `nvidia-smi --query-gpu=memory.total` minus `HEADROOM_MB`
  (1024); `clean_budget_mb` caps at 1 TB). `decide(mode, local=, budget_mb=,
  orchestrator_mb=, incoming_mb=) -> (bool, reason)` is the ONE decision table:
  never → no; remote → no; always → yes; auto → yes only when
  orch + incoming > budget (no budget known → no). `is_local_url` treats
  localhost/loopback/0.0.0.0/private ranges/bare hostnames/`*.local|lan|internal|
  home.arpa`/empty as local; `engine_is_local(engine)` uses the engine's
  `base_url` else the `ollama_url` setting. `orchestrator_size_mb(model)` =
  the matching GGUF file size (launch_profiles `_all_ggufs`), else 0.
  `evict(model, engine)` uses `engine.unload` when `verb_caps()["unload"]`,
  else `ollama.unload_model` (keep_alive: 0); returns
  `{ok, model, freed_mb, error?}` and never raises.
- **Diffusion:** `evict_for_diffusion(profile, ctx)` runs before the adapter
  call, skips a non-local `base_url`, and appends `· orchestrator evicted
  (~N MB)` to the `[image ok]` row. Diffusion profiles gain an optional
  `vram_mb` (0 = unknown, `diffusion.MAX_VRAM_MB` cap, 422 on junk) that feeds
  the auto budget; `diffusion_profiles_text()` lists `vram: N MB`.
- **Sub-agent:** `evict_for_subagent(ctx, sub_engine, sub_model)` evicts only
  when the sub-agent shares the parent's engine object (`sub_engine is
  ctx.engine`), the model differs, and that engine is local; the note lands as
  a `[orchestrator evicted — reloads on the next round]` line under the
  `[subagent · ...]` header (`_format_subagent_result(evict_note=...)`).
- **Reload:** nothing special after the tool returns — the tool result is
  appended to `working` and the loop calls the engine again, so llama.cpp /
  Ollama reload the orchestrator on demand.
- **Settings UI:** SettingsModal's diffusion section gains an eviction select
  (`auto|always|never`, commits immediately) + a VRAM budget input; each
  diffusion profile row gains a `vram_mb` field. App.jsx `diffusion` state
  carries `evictMode`/`vramBudgetMb` and the payload sends
  `evict_orchestrator` / `vram_budget_mb`.
- **NOT done:** the vision-aware tool result (an image in a tool row needs an
  `images` field on the tool message, which the tool role does not carry —
  it would mean re-sending the image as a user message).
  No real diffusion server or GPU was exercised — the unload path is verified
  with a spy engine.
- Harness: `report/report/repro-vram-evict.py` (settings + profile 422s and
  round-trips, `decide` table, `is_local_url`/`engine_is_local`, e2e
  generate_image per setting with an unload spy, run_subagent same/different
  model + different engine, frontend source checks).

## Context conservation — AGENTS.md summary + 99% fork (2026-12-29)

- **`backend/context_summary.py`** (new): `TEMPLATE` (Goal / Decisions / State /
  Files / Next / User prefs), `summary_path(conversation_id, code_mode)` —
  build mode with an active project → `<workspace_root>/<project>/AGENTS.md`
  (the working dir's repo; the model may gitignore it), casual (and build with
  no active project) → `DATA_DIR/summaries/<conversation_id>.md` (private to
  the chat, read back only for that chat's fork). `read_summary` /
  `write_summary` (cap `MAX_SUMMARY_CHARS` 12000), `inject_summary(sys_prompt,
  text)` (system-prompt addendum — never a fake user message; empty text =
  prompt unchanged), `transcript_text` (thinking stripped, tail-capped
  `SUMMARY_INPUT_CHARS` 24000), `summarize_conversation(conversation,
  messages, engine, model)` = one non-streaming `engine.stream_chat` with
  `think=False` (the `one_shot_text` pattern, `SUMMARY_MAX_TOKENS` 1200);
  raises so the caller falls back to the stored summary.
- **Two writers:** the model via the `save_context` tool (19th built-in,
  everywhere tier, `can_disable` True — registry row + TOOLS schema +
  `agent_loop.execute_tool` branch; result `[context saved] <path> · N chars`,
  empty summary rejected, disabled → tier-gate refusal) and the backend's
  forced summary turn at fork time (guarantees a fresh summary even if the
  model never wrote one).
- **`POST /api/conversations/{id}/fork`** → new conversation row (same
  `code_mode`, model, provider pin, temperature, context_length, think) seeded
  with the summary as a system-prompt addendum; NO messages copied. The source
  keeps its history and gets `forked_to` (new column, migration in
  `store.init_db`, exposed by `_conversation_dict` / `update_conversation`) so
  `/chats` shows "→ forked". `store.fork_conversation(conversation_id,
  system_prompt, title)` is the helper. Response: `{ok, conversation,
  forked_from, summary: {chars, path, source: model|stored|none}}`.
- **Measurement + event:** `agent_loop.context_usage(stats, ctx, working)` =
  real `stats.prompt_tokens` (Ollama `prompt_eval_count` / OpenAI
  `usage.prompt_tokens`), char/4 estimate of the outgoing payload when the
  server reports no usage, vs the chat's `context_length` when set, else
  `min(server_context, max_context)` from the capability probe, else
  `stats.num_ctx`. `run_tool_loop` emits `context_warn {used, limit, pct,
  level}` (`level: warn|fork`) after each completed round — once per level per
  request, persisted turns only (a sub-agent's nested loop stays silent).
  Thresholds: settings `context_warn_pct` (0.80) / `context_fork_pct` (0.99),
  validated as a pair (`0 < warn < fork <= 1`, 422 otherwise).
- **Frontend:** `api.js` dispatches `onContextWarn` + `forkConversation(id)`;
  `App.jsx` keeps `ctxWarn` + a per-conversation dismissal set, renders the
  `nudge-bar` banner (80% hint / 99% fork prompt) with `[ fork ]` /
  `[ dismiss ]`, `forkChat()` switches to the new chat and prints
  `// forked [a] → [b]`; `/chats` appends "→ forked" to a forked chat's label.
- **Guidance:** casual guidance names `save_context` when armed; the build
  directive carries the "keep AGENTS.md current" CONTEXT note. Both drop it
  when the tool is disabled (armed-set pattern, unchanged otherwise).
- Harness: `report/report/repro-context-fork.py` (76 checks: template/path
  resolution, write/read/cap, inject, transcript, registry + schema + arming,
  save_context e2e, threshold events incl. fallback + probe window, fork route
  incl. stored fallback / empty chat / 404 / build project file, settings
  422s, store migration, frontend source).
- **NOT in v1:** attachment copy on fork, a streaming fork progress event, a
  settings UI for the two thresholds (API only), and any live-engine
  verification of the summary turn (fake `stream_chat` in the harness).

## Image generation events — image_start / image_done (2026-12-29)

- **Channel:** `execute_tool` emits no events, so `ToolContext` gains
  `events: list = field(default_factory=list)`. A long tool appends
  `{"image_start": ...}` / `{"image_done": ...}` to `ctx.events`;
  `run_tool_loop` drains it with `_drain_events(ctx)` (pop-all → list).
- **Live, not batched:** the non-subagent branch runs
  `asyncio.create_task(execute_tool(...))` and polls every 50 ms
  (`while not task.done(): drain → yield; await asyncio.sleep(0.05)`), then
  drains once more after `task.result()`. Without the task the events would
  only surface after the render finished, which is the whole point of the
  spinner. `finally: if not task.done(): task.cancel()` keeps disconnect
  semantics (closing the parent generator cancels the tool task).
- **Order per call:** `tool_start` → `image_start` → `image_done` → `tool`.
- **Shapes:** `image_start {profile, prompt (120-char preview), width, height}`
  (width/height null when the model omitted them — the adapter clamps);
  `image_done {ok, filename, elapsed}` on success,
  `image_done {ok: false, error}` on adapter failure or a failed attachment
  save. No event is emitted for the argument-validation rejections (they
  return before the render starts).
- **Frontend:** `api.js` dispatches `onImageStart` / `onImageDone` (mirrors
  `onToolStart`/`onTool`). App.jsx `onImageStart` pushes a system line
  `// generating image (profile · WxH) ...` with `spinner: true` and records
  `pendingImageRef`; `onImageDone` rewrites that same line to
  `// image ready: <filename> · <elapsed>s` or `// image failed: <error>` and
  clears the flag. ChatView renders `<span className="image-spinner" />` for a
  system message with `m.spinner`; `index.css` has `.image-spinner` +
  `@keyframes image-spin` (8px ring, 0.8s linear). The `[image ok]` tool row
  format is unchanged.
- Harness: `repro-diffusion.py` covers the event sequence, both payloads, the
  drained queue, the HTTP-500 path (`image_done ok=false`), and the frontend
  source + built-bundle strings.

## /web browser pane (right split pane)

- `/web <url|query>` opens a lightweight browser in the right pane (ArtifactPane
  browser mode): URL bar, back/fwd/refresh, engine picker (default Bing), badge
  (`✓ html` / `✗ js` / `✗ blocked`), `[ open externally ]`, `[ summarize page ]`.
  No search API/scraping — all of that was deleted.
- **Link clicks → pane (GTK + Windows):** result links are `target="_blank"`.
  GTK: pywebview's own `decide-policy` handler (`gtk.py` `on_navigation`) runs
  first and would `load_url` the main webview (replacing the app). `desktop.py`
  `_install_new_window_handler` DISCONNECTS it (`disconnect_by_func`) and
  installs one wrapper: `_blank` → `window.__su1raOpenInPane(url)` +
  `decision.ignore()`; everything else delegated to pywebview's `on_navigation`.
  Install-once guard (`wv._su1ra_pane_nav`) — `events.loaded` fires for splash
  AND app. **Windows (2026-10-16):** the same bug persisted on the WinForms/
  EdgeChromium backend (user hit it on the Windows boot) — pywebview's
  `EdgeChrome.on_new_window_request` calls `load_url` (sets WebView2 Source →
  replaces app). Added `_install_new_window_handler_win()`: on `nt` the
  dispatcher routes to it; it finds `winforms.BrowserView.instances` →
  `EdgeChrome`, marshals onto the UI thread via `wv.Invoke(Action(...))` and
  polls up to ~4s until the native `CoreWebView2` is ready (it's only reachable
  on the UI thread, but `events.loaded` callbacks run on worker threads), then
  detaches `NewWindowRequested` and attaches a handler that
  `set_Handled(True)` + `ExecuteScriptAsync("…__su1raOpenInPane(…)")`.
  Iframe sandbox MUST keep `allow-popups` (it carries the URL; without it WebKit
  sends about:blank).
- **Bing redirects:** results are `bing.com/ck/a?...&u=a1<base64url>`;
  `unwrapRedirect()` (App.jsx) decodes them in `browserNavigate` and
  `__su1raOpenInPane`, otherwise the backend fetches a JS stub → `✗ js`.
- **Summarize:** `/api/page/summarize` returns page text (~12k cap);
  `conversation_id` is optional (null on a fresh boot with no chat — was a 422).
  Frontend sends it via normal `send()` (creates chat + loads model). ChatView
  renders these messages as `// summarize page: <title>` (`PAGE_SUMMARY_RE`,
  display-only; full text stored/sent; no `[ edit ]`).
  **Wrong-`?`/no-summarize on some pages (fixed 2026-10-16):** the badge +
  summarize button are driven by the backend's own `page_info`/`fetch_page_text`
  httpx probes. When a page bot-blocks the backend's egress IP (e.g. Wikipedia
  returns 403 to a Cloudflare-WARP-routed Python egress, while the WebView2
  iframe renders it fine on a different path) the probe yields `kind=binary`/
  `unknown`, which used to fall through to a `?` badge + "checking page..." with
  NO summarize button. Now: such pages show `✗ probe` + a "couldn't probe from
  the backend" note and STILL offer `[ summarize page ]` (best-effort — 502s
  with a clear message if genuinely unreachable). The iframe (real browser
  stack) keeps powering the visible page regardless.
- Known limits: in-iframe navigation isn't tracked (summarize uses the last
  pane-level URL); Google/Brave/DDG refuse framing.
- **Resource cart (2026-10-17):** `[ add to cart ]` beside `[ summarize page ]` stages the
  page (dedupe by URL; per-row raw/summarize select; cart persists in localStorage
  `su1ra_cart`). When the model's `request_resources` ask is pending (1.5s poll in
  App.jsx), a **composer resource strip** lists the topics with `[ find in /web ]` buttons
  (opens the pane pre-searched, same as `/web <query>`), `[ send cart (n) ]` / `[ skip ]`
  at the input — the loop is one click each without touching pane chrome. Send =
  `POST /api/context/cart/send` → pages stored as [doc N] documents → synthetic
  "Resources provided per your request…" user message. Skip = fulfill + "User declined…".
  `snap to cart` screenshots the pane INTO the cart (kind:image; capturePage(dest)).
- **Pane divider drag:** `onPointerDown` (NOT onMouseDown — pointer capture needs a
  pointerId), `body.pane-resizing` disables iframe/pane pointer events during drag,
  width clamped to `[280, min(1200, innerWidth - 360)]`.

## Settings (autosave — no Save/Cancel)

- Text inputs debounced 500ms; dropdowns/swatches/toggles save instantly
  (`commitNow`); flush-on-unmount; `/settings` gated on boot completion.
- Defaults (`default_system_prompt` / `default_temperature` /
  `default_context_length`) persist in the settings store; new conversations inherit
  them. Do NOT create conversations with `{model}` only — that was the original bug.
- Engine selector: Auto/CPU/GPU + TWO independent checkboxes (Vulkan, integrated
  GPU) with live detection (`GET /api/gpu`:
  nvidia-smi, vulkan loader, adapter names), env preview, `[ restart server ]`
  (`POST /api/ollama/restart` refuses foreign servers). `ensure_running` applies
  `engine_env()` to spawned servers.
  **Hard switches (2026-10-19):** in auto+gpu modes `engine_env()` emits
  `OLLAMA_VULKAN` and `OLLAMA_IGPU_ENABLE` as explicit 1/0 per checkbox
  (`engine_vulkan` / `engine_igpu` settings; cpu mode still hides every
  backend). Rationale — stock 0.40.x defaults cut both ways: Vulkan runner libs
  load by DEFAULT (unchecked used to silently stay on) while Vulkan iGPUs are
  DENIED by default (`discover.integratedGPUAllowedByDefault`: CUDA +
  whitelisted ROCm GFX only), so the old gpu-mode unconditional
  `OLLAMA_IGPU_ENABLE=1` could let an iGPU steal the model from a discrete
  card (RX 580 gfx803 is invisible to ROCm — Vulkan is its only offload path;
  the bundled engine ships `lib/ollama/vulkan/ggml-vulkan.dll`). FX: friend =
  Vulkan ✓ + iGPU ✗; iGPU-only box (Arrow Lake) = both ✓. Upgraders on gpu
  mode with a previously-implicit iGPU offload must tick iGPU once — the env
  preview shows exactly what a restart will apply.
- Settings modal shows the EFFECTIVE system prompt (per-chat else global default).
- Session-scoped (reset at every app start): `show_stats`, `ide_open`. Everything
  else (accent, brightness, ide_width, ollama_url, sandbox_tools, loadout_*,
  workspace_root, defaults) persists.
- Loadout persistence had a real bug (picks never reached backend; fixed via
  autosave) — retest pending.

## Failure UX

- OOM chat errors → friendly "model too large for this machine's memory" (match
  killed/oom in Ollama's body).
- Model-hub pulls check server-side free disk (Ollama models dir — `~/.ollama/models`
  default, `%OLLAMA_MODELS%` override) against 1.1× size on the first progress
  event; cancel upstream if short. `/api/disk` powers the hub header readout.
- Ollama install: 25s client watchdog, 90s backend stall watchdog — 0%-forever is
  impossible by construction. On failure: animated "troubleshooting..." bridge that
  re-checks state (extraction usually succeeded → recovers to `[ start ollama ]`
  with zero re-download), then one auto-retry. Splash give-up is 240s (cold boot
  after install can exceed 60s).
- Post-install status staleness: setup box resolves App on any observed server
  running-edge; `refreshStatus` also reloads models.

## Platform notes — Windows

- Spawned ollama servers go in a **kill-on-close Job Object** (exact 144-byte
  extended-limit struct — basic class rejects with err 87) + scoped child-reap;
  closes the llama-server.exe orphan/leak class. Linux: killpg.
- `/eject` also kills `llama-server.exe`.
- **Never spawn `sys.executable` as a child (2026-10-15):** frozen, it IS
  `su1ra.exe` (the bundle ships `python3xx.dll`, no `python.exe`), so the
  `run_python` tool RELAUNCHED THE APP — a second Su1ra window whose boot log
  came back as "tool output", then `// timeout — killed after 30s`. Use
  `runner.python_exe()` everywhere (main.py's editor copy is now an alias); it
  also skips the zero-byte Store alias in `…\WindowsApps\` (would open the
  Store) and honours `$SU1RA_PYTHON`; no interpreter → clean tool result, never
  a blind spawn. `runner.child_spawn_kwargs()` adds `CREATE_NO_WINDOW` (nt only
  — POSIX raises on a non-zero creationflags) so console children do not flash
  terminals; applied to runner, `/api/run` legacy path, `ollama._run_capture`.
  Still open: `desktop.py` has no single-instance guard, so a relaunch = two
  windows + a second :8000 backend.
- **WSL sandbox backend (2026-10-16):** Windows tool runs route through
  `wsl.exe -d <distro> -u root --cd / -e bwrap …` when `sandbox_backend` ∈
  auto|wsl (default auto); off, or no WSL/bwrap/python3 → unsandboxed with a
  loud label carrying the exact one-time install command. Distro-prep gotcha:
  plain `pacman -S` fails on a stale db — use
  `pacman -Syu --needed --noconfirm python bubblewrap` via `-u root`
  (no password). Probe with `command -v`, never `which` (absent on Arch).
  Model code is piped to `python3 -I <stdin>` — NEVER part of the argv
  (wsl.exe quoting); workdir binds rw at /work (`win_to_wsl` → drvfs), no
  /mnt (Windows drives invisible), uid 65534, no network. Warm probe at boot
  (off the request path) so the distro cold start isn't counted against the
  cap: inner timeout stays 30s (inside bwrap), outer wait_for loosened +15s.
  `sandbox:` field in tool results now says wsl / on / off / unavailable.
  Editor runs stay unsandboxed; Linux bwrap path untouched.
- **Sysmon (2026-10-15):** `/api/sysmon` + background sampler (2s, pure stdlib
  — no psutil) in main.py; `SysMonitor.jsx` renders 2x2 SEGMENTED meters (10 fixed-px
  blocks between [ ], ghost blocks when idle; G/M/D/C, colors from the
  accent-derived hue family (G = accent, M = --h-b, D = --h-c, C = --h-d —
  NOT hardcoded green/amber/blue anymore; inline `--sm-c` per cell),
  no numbers, tooltip only; NEVER %-width fills inside the shrink-to-fit track —
  that rendered every bar at 0px). States: live / unavailable (flat line) /
  offline (cluster dimmed) fixed bottom-left in the
  composer foot; hidden < 1180px. GPUs: `backend/gpumon.py` (in spec
  hiddenimports) → `gpus` list, iGPU FIRST. Windows = DXGI EnumAdapters1
  (ctypes vtable: factory slot 12, GetDesc1 slot 10; skip software adapter)
  + PDH `\GPU Engine(*)\Utilization Percentage` (sum per engine, adapter =
  busiest engine — Task Manager rule; any vendor incl. Intel iGPU/Vulkan) +
  `GPU Adapter Memory` for the tooltip. Linux = AMD sysfs + nvidia-smi.
  Layout: col1 = M then G_{n-1}..G₁, G₀ at the BOTTOM (extra GPUs stack
  upward on G₀); col2 = D over C; columns bottom-aligned. shutil.disk_usage has NO `.percent` — compute used/total.
- pywebview **frameless chrome is PARKED**: flaky WinForms init race in pywebview
  6.2.1 (app hang, black window, intermittent — bisected clean at every step).
  Do not retry without a newer pywebview or different shell. Mitigations that stay:
  splash self-navigates via JS poller (never `load_url`/`evaluate_js` from worker
  threads), `PostMessage` for the icon.
- Theme flash fix: `serve_index()` stamps `window.__SU1RA_THEME__` into served
  index.html; `theme.js` seeds from it — first paint uses saved accent/brightness.
- Data: `%APPDATA%\su1ra\app.db` (Linux: `~/.local/share/su1ra/`).

## CSS gotchas (hit before)

- **`setAccent` guard (2026-10-17, black-screen class of bug):** the component
  `saveSettings` must NEVER `setAccent(newAccent)` unconditionally — a caller without
  `accent:` (e.g. the /build project reset) undefines the theme, the `[accent]` effect
  runs `applyAccent(undefined)` → `hexToRgb(undefined).slice` throws → React unmounts →
  near-black empty window. Guarded + `applyAccent` falls back to `DEFAULT_ACCENT`.
  Note: a DOWN ollama masks it (`getStatus()` throws first). Suspect this class when the
  app shows the bare black body.

- `.modal input { width: 100% }` out-specifies single-class rules — any new input
  inside the modal needs a `.modal`-scoped override or it stretches and crushes
  flex siblings (broke the ctx slider once; commit 0d65371).
- `.gitattributes` marks `yarn.lock` linguist-generated.
- `body.pane-resizing .ide-pane { pointer-events: none }` (pane-drag mute)
  reaches INSIDE the pane and kills the `.ide-split` drag row — keep the
  override `body.pane-resizing .ide-split { pointer-events: auto }`.

## Command surface

/help · /models (+ `pull <name>`, `get [query]`) · /chats · /delchat (<n|id>, `all`
wipes everything) · /clear (current chat messages only, chat + settings kept) ·
/newchat · /build (toggle; `<msg>` one-shot; /code hidden alias) · /casual · /modes · /mkdir · /cd ·
/think (bare = the ladder menu; `off|low|med|high|ultra|auto`, this chat, persisted) ·
/rename <title> (names the current chat; freezes it against auto-title) ·
/settings · /ext (Extensions manager) · /stats · /logsave [md|json|txt] · /editor (/ide alias) · /eject · /connect · /web <url|query>

## Editor pane (2026-10-15 — renamed from /ide, general-purpose)

- **v2 same day:** files live in `~/Documents/.scratch` (`editor_root()`; the
  legacy APPDATA scratch is copied over once). Subpaths are first-class:
  `_editor_rel_path` validates per segment (no `..`), run cwd = the file's
  PARENT dir (sibling imports), save auto-creates parents. `/api/editor/open`
  reads a file back into the buffer (400k cap; `rel` is `as_posix()`), 
  `/api/editor/tree` = recursive listing (depth 5, 800 entries), 
  `/api/editor/mkdir` makes folders or empty files. **`/api/editor/delete`
  (2026-10-17) = user-side file/dir delete (rmtree for dirs; traversal + root
  refused)** — the model's workspace tools still have NO delete, by design.
  Frontend: per-row `−` (two-click confirm − -> `sure?`; native confirm() is
  unreliable in webviews); deleting the open file resets the buffer.
  Filled `.btn-solid` action buttons (+ .ghost/.done variants) on the NEW
  surfaces (explorer head, browser foot, resource strip, cart) — pane chrome
  keeps the [ bracket ] style. CodeMirror 6
  (basicSetup + per-ext lang; theme Compartment follows data-mode; Mod-s
  keymap + window ctrl+s), explorer sidebar (open / +file / +dir / row
  delete), dirty = `code !== snapshot` → `· unsaved` marker. run() reads `codeRef`.
- `/editor` toggles the right pane (hidden `/ide` alias kept). Settings keys
  STAY `ide_open`/`ide_width` (DB compat — same precedent as `code_mode`).
  Component: `EditorPane.jsx`; state editorOpen/editorWidth/editorCode/editorName.
- The buffer belongs to a FILENAME (header input, default scratch.py). Run
  SAVES the buffer to `<DATA_DIR>/scratch/<filename>` and executes the FILE by
  extension: .py → python (frozen-aware `python_exe()` — sys.executable in the
  bundled exe is su1ra.exe, NOT python; fall back PATH python/py), .js/.mjs/.cjs
  → node, .sh/.bash → bash/sh, .ps1 → powershell -File, .bat/.cmd → cmd /c,
  .rb/.pl/.lua. Missing interpreter / non-runnable ext (md, txt, json…) →
  clean 422 (frontend disables run: "save only"). Filename validated by
  `_FILENAME_RE` (basename, no traversal). `POST /api/editor/file` saves
  without running. Legacy (non-PTY/Windows) path spawns argv with 30s cap;
  Linux PtySession now takes (argv, cwd, env) — generic exec, was python -c.
  attachEditorRun labels `// attached: editor run — <file> (exit n)` with
  ext-matched fence.
- **btop panels (2026-10-15):** every pane section is a `.panel.h-a/b/c`
  box (scratch explorer=h-b, code editor=h-a, output=h-c) with punched
  `.panel-title` + `Corners()` glyphs (┌┐└┘ on the border line). Panel hue
  = one custom prop `--ph` / `--ph-line`; the four hues come from
  `theme.js` `deriveHueFamily(accent)` (analogous rotations +45/−50/+105,
  sat damped) set by `applyAccent()` as `--h-a/b/c/d` — recolors the whole
  system on every accent pick.

## History semantics

- **Chat naming (2026-10-19):** every chat gets a title three ways, priority =
  manual > AI > derived. (1) First user message stamps `derive_title(content)`
  (whitespace-collapsed single line, 48 cap — was raw `content[:60]`, which is
  where every chat became "hi"). (2) After the FIRST exchange completes, the
  frontend fire-and-forgets `POST /api/conversations/{id}/auto-title`
  (`generate_chat_title` = one-shot non-streaming /api/chat on the chat's own
  model, think:false, num_predict 32, 20s timeout; `_clean_llm_title` strips
  think wrappers/"Title:" labels/quotes and takes the first line; ANY failure
  → falls back to the derived title; never raises). Response patches
  conversations state — header + /chats update live. Trigger = `firstExchange`
  (no user/assistant messages in state at send time); skipped on abort; old
  chats already titled "hi" are NOT retro-fixed (no messages-empty moment —
  /rename them). (3) `/rename <title>` PATCHes the title and sets
  `conversations.titled_manually = 1` (migration, ALTER + DEFAULT 0) — the
  auto-titler and re-derive NEVER touch a manual title. `/clear` wipes title
  AND the flag (blank slate, auto-title fires again on the next exchange).
  Harness `report/report/repro-chat-naming.py` (LLM monkeypatched).

- User messages render copy / edit / redo; edit + redo truncate via
  `DELETE /api/messages/{id}/following` then resend. Chat stream emits real
  `user_id` (first event) and `assistant_id` (done event) — UI must target DB ids.
- Artifact HTML block extraction is tolerant (unclosed fence, case-insensitive);
  open/download buttons render only when extraction succeeds (commit 5100c13).

## Models seen in the wild

- Linux daily driver: `ornith-1.5:9b` (ollama library; qwen35 base, 9B, 262k ctx,
  Q4_K_M; tools/thinking/vision — native tool calls work well). `deepseek-r1:1.5b`
  never emits tool_calls (content-fallback path). qwen2.5-coder:7b was removed.
- **Level-aware think (verified 2026-10-19 against ollama source + live /api/show):**
  on the bundled 0.40.1 engine only the gpt-oss family (harmony) maps Think to
  low/medium/high — every other installed model is bool-only, so `/think off` is the
  real ctx lever. Newer engines (renderer layer) add: Qwen3.8 (false/low/medium/xhigh —
  unsupported strings fall to DEFAULT xhigh, our "high" included), glimmer
  (false/low/medium/high/max), nemotron3nano v3.5 (+"medium"). See session-log.
- Windows box holds: Qwen3.8-9b/4bD, gemma4:e4b, qwen3.5:4b.

## Build / run

- From source: `python -m venv .venv` → `pip install -r backend/requirements.txt`
  (+ pyinstaller for packaging) → `cd frontend && npm|yarn install && build` →
  `.venv/bin/python desktop.py` (Windows: `.venv\Scripts\`).
- **Both `package-lock.json` and `yarn.lock` are tracked — pick one** (README still
  says yarn; user moved toward npm).
- Dev loop: `uvicorn main:app` in backend/ + dev server in frontend/. Backend serves
  the built UI itself on :8000 — the reliable way to click through.
- Windows installer: `packaging\build-windows.bat` (ISCC falls back to per-user Inno
  path) + `su1ra.iss` → `packaging/output/Su1ra-setup-x64.exe`. Bundle: dist, ico,
  svg, sysp.txt. The exe is tracked in git BY USER CHOICE (rebuilds add ~19 MB each
  to history — revisit if the repo balloons).
- Distribution: github.com/pranesharp/su1ra (public). v0.3.3 release exists; the
  Windows installer was rebuilt 2026-12-20 (commit `3408820`, SHA256
  `089b1e5e...`, still v0.3.3) but NOT yet uploaded to the release. Pending:
  upload + SHA256 checksums + terminal-styled landing page wired to
  `releases/latest/download/Su1ra-setup-x64.exe`.
- Latest local rebuild: 2026-12-29 20:43 (diffusion profile `steps` field +
  sd-server model awareness), SHA256
  `dcbabc158543e91c97e87e69256f510cfbae7361e1cb9e2ab3428f4236d253d9`,
  30,862,434 bytes, ProductVersion 0.3.3. Built via
  `packaging\build-windows.bat` (yarn build → PyInstaller → ISCC). Not
  uploaded.
- Previous local rebuild: 2026-12-29 19:58 (on `754163e`: diffusion timeout_s +
  sampler/scheduler), SHA256
  `01dd120ab5d66c75f2ed9742a1d913c013b553ff94bee760179a90adf2521a68`,
  30,859,025 bytes, ProductVersion 0.3.3.
- Previous local rebuild: 2026-12-29 18:23 (on the diffusion bare-host→/v1 fix,
  uncommitted `backend/diffusion.py`), SHA256
  `3d07a96074cec71192ab408d45ab32ad117f91c54fc62676a6b2a9370998970f`,
  30,854,031 bytes, ProductVersion 0.3.3.
- Previous local rebuild: 2026-12-29 17:27 (on the update-banner/download fix),
  SHA256 `027e02a78cf1194e4758aed19040794bbc15be8a35eb23e2f49243db7023d27d`,
  30,855,270 bytes, ProductVersion 0.3.3.
- Previous local rebuild: 2026-12-29 17:14 (on `493aa9b`, context conservation +
  VRAM eviction + image events), SHA256
  `c0ec5afdf25980a0e198e3a12def6584079b63a6a3d2e6e5c64ef5044cd601e3`,
  30,847,709 bytes, ProductVersion 0.3.3.
- Previous local rebuild: 2026-12-28 21:29 (on `65a7104`, diffusion Phase 0 —
  `diffusion_profiles`, `generate_image`, EngineIntro diffusion cards), SHA256
  `555131b237b15aa5c5066e4cdc937bd87cb442ace94d4d8d5f92d032dc6e6422`,
  30,828,965 bytes, still v0.3.3.

## Parked / someday (from report/report/fplan.md)

- In-chat allow/disallow popup for out-of-bounds ops (pausable agentic loop)
- /mkdir scaffolding contents · history-stripping of superseded artifacts ·
  preview scroll/slide-state preservation · frameless chrome revisit ·
  real .pptx path (python-pptx) — (WSL execution backend toggle: DONE — shipped
  2026-10-16, see the "WSL sandbox backend" bullet under Platform notes) ·
  per-engine feature toggles + first-class Unsloth / LM Studio profiles
  (fplan "Approved / queued", discussed 2026-12-19)

## Arch/Linux fresh-machine setup (learned 2026-10-13)

- System needs: gtk3, webkit2gtk-4.1, python-gobject (pacman). The venv hides system
  site-packages by default, so `import gi` fails inside .venv even with python-gobject
  installed — bridge it: echo "/usr/lib/python3.14/site-packages" >
  .venv/lib/python3.14/site-packages/system-gi.pth (or create the venv with
  --system-site-packages). Verify: `gi.require_version('WebKit2','4.1')` imports.
- Desktop boot sequence in the log: backend ready → ollama detected → ollama ready.
- Engine install via in-app flow proven on this machine: real 1.44 GB stream, extract,
  spawn from <app>/ollama/bin/ollama; models in ~/.ollama survive engine removal.

## Current state (2026-12-19)

- **v0.3.3** — multi-engine release. Engine layer (`backend/engines/`), launch
  profiles, `/term`, casual tool tiers, one-click llama.cpp installer, in-app
  update check (+ same-version build stamp), llama.cpp aux GGUF auto-detect
  (mmproj/mtp), Qwen4 Engram lazy-load toggle, trained-vs-server context labels,
  first-run **engine picker** (`EngineIntro.jsx`: Ollama / llama.cpp / LM Studio /
  custom server — ChatView empty state + SettingsModal provider panel).
  Details: the Layout + /build sections above; `report/report/fplan.md` has the
  per-feature boxes; `report/report/session-log.md` has the full account.
- **Model file browser (2026-12-20):** `GgufBrowser.jsx` (`[ browse ]` in the
  llama.cpp launcher in SettingsModal + EngineIntro) lists every drive root,
  navigates folders, shows `.gguf` files with size/kind, and does a recursive
  search (`root` + query). Backend: `launch_profiles.browse_dir()`,
  `search_ggufs(root, query, limit)` (skips hidden/system dirs, cap 200),
  `gguf_info(path)` (aux/engram/context for any picked file); routes
  `GET /api/provider/gguf/browse|search|info`. `detect_aux` now scans the
  model's OWN directory (not just the auto-scanned folders), so a model on
  `E:\` finds its mmproj/mtp next to it. Harness: `repro-gguf-browser.py`.
- **launch() path validation (2026-12-20):** `launch()` rejects a folder path
  (`'E:\models' is a folder — pick the .gguf file inside it`) and a non-.gguf
  file with a clear error; fallback to `find_ggufs()[0]` only when no path was
  given. (A folder handed to llama-server `-m` fails as "Permission denied".)
- **Startup flags box (2026-12-21):** `launch_flags_ollama|llamacpp|lmstudio`
  settings (SettingsModal `FlagsBox`, debounced autosave, survive restart);
  clickable default chips (hover = description). `_flag_args` appends to the
  llama-server command, Ollama turns `KEY=VALUE` into env, LM Studio appends to
  `lms server start`. `_shsplit` is `shlex.split` (quote-aware — `-ot "regex"`
  stays one arg).
- **MoE offload facts (2026-12-21, verified against llama-server build 13411):**
  `--cpu-moe` keeps ALL MoE experts on CPU — the GPU runs the dense layers
  only; `--n-cpu-moe N` is the partial split (first N layers' experts on CPU,
  rest on GPU). `-ot` given twice is DEPRECATED (only last value used) and
  `NONE` is not a buffer type — only `CPU` and `Vulkan0` exist, so there is NO
  SSD tier; only Engram streams from disk (`--lazy-mode on`). The flags-box
  chips are the four basics: `-ngl 99`, `--cpu-moe`, `-fa on`,
  `--cache-type-k q8_0 --cache-type-v q8_0` (the old `-ngl 99 --n-cpu-moe 20
  -fa on` chip was removed 2026-12-21 — the user's CUDA issue was a system
  problem, not the app; the LAN-server command that works is
  `-ngl 99 --cpu-moe -fa on --cache-type-k q8_0 --cache-type-v q8_0`).
- **Build mode always offers tools (2026-12-20):** the capability probe is a
  heuristic; build mode (`body.code_mode`) sends the full toolset regardless
  (a chatty model answering the probe in text was marked toolless and got no
  tools array). `ollama_native` honors `/caps tools on|off` overrides.
- **Extensions manager Phase 0 — built-ins (2026-12-28):** `backend/tool_registry.py`
  (registry + `disabled_tools` setting), chat filter + prompt guidance derived
  from the armed set, tier gate refuses disabled tools, `GET /api/extensions/builtins`,
  `ExtensionsModal.jsx` (Built-ins tab live; Tools/MCP/Skills placeholders) from
  Settings' `[ extensions ]` button and `/ext`. Harness:
  `repro-extensions-builtins.py` (46 checks, all pass). Frontend built OK; live
  modal click-through was NOT verified (browser tool auto-mode gate refused the
  clicks — see session-log). Phases 1-4 + non-tool feature toggles remain.
- **Harnesses** (in `report/report/`, run with
  `XDG_DATA_HOME=$(mktemp -d) APPDATA=$(mktemp -d) .venv/Scripts/python.exe
  report/report/<name>.py` on Windows): repro-engines-{adapter,commands,launch,
  term}.py, repro-casual-tools.py, repro-engine-install.py, repro-llamacpp-aux.py,
  repro-context-note.py, repro-update-check.py, repro-think-levels.py,
  repro-chat-naming.py, repro-resource-cart.py, repro-split-thinking.mjs,
  repro-tool-loop.py, repro-agent-loop.py, repro-mode-prompts.py,
  repro-engine-switches.py, repro-editor*.py, repro-gguf-browser.py,
  repro-extensions-builtins.py.
  Pre-existing failures (2026-12-28, unchanged by Phase 0): repro-engines-launch.py
  (1, stale reclaim, Windows `_cmdline` stub); repro-mode-prompts.py (4 — casual
  now always carries CONTEXT_NOTE_RULE, harness asserts exact equality);
  repro-casual-tools.py (2 on Windows — sandbox label is `wsl`, harness expects
  `on`; containment checks pass); repro-resource-cart.py (stale stub lacks
  `max_tokens` kwarg). Pruned 2026-12-20: repro-build-cache.py
  (Windows harness setup failures), repro-websearch-datetime.py (stale), and
  the duplicate report/AGENTS.md.
- **CRLF gotcha (2026-12-28):** `core.autocrlf=true` on this Windows box, so
  working-tree text files are CRLF while HEAD is LF. `repro-split-thinking.mjs`
  reads `frontend/src/components/ChatView.jsx` raw from the working tree and
  matches `\n}\n`, so a CRLF copy fails with `could not find end of
  splitThinking` (19/19 pass after stripping CR). Fix: `sed -i 's/\r$//'
  frontend/src/components/ChatView.jsx` (or equivalent) and re-run; a future
  `git checkout`/`git reset` on that file reintroduces CRLF. `.gitattributes`
  has no `eol` rules (only `yarn.lock linguist-generated=true`).
- **Open / unverified:** live Settings UI render of engram/mmproj/mtp/context
  labels not click-verified; launching a real llama-server with aux/engram flags
  not tested end-to-end (Qwen4 GGUF download pending); new installer not uploaded
  to the GitHub v0.3.3 release; per-engine feature toggles + first-class Unsloth
  / LM Studio profiles are a fplan item (not started). EngineIntro was
  click-verified in the browser (all 4 cards, install/start/connect paths) but
  its visual layout was not screenshot-verified (browser screenshot tool timed
  out). ExtensionsModal (Built-ins tab) is build-verified + API-verified but not
  click-verified in a live window (browser tool gate refused clicks).
- Machine state: Windows box, venv `.venv`, UI rebuilt, llama-server at
  `C:/llama-cpp/llama-server.exe` (build 13411). Models change often — never
  trust a stale model list.
- User communicates goals + discusses before builds. Verify UI claims by clicking
  the live app (backend serves built UI on :8000) — API-level green does not
  prove the pane rendered.
