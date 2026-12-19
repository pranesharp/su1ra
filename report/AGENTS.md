# AGENTS.md — Su1ra v0.3.2

Local-first, terminal-styled desktop chat app for Ollama models. Everything runs on
the user's machine: React+Vite frontend, FastAPI backend (:8000), pywebview desktop
shell (`desktop.py`). This file carries project context across machines/sessions —
keep it current. (Rebuilt 2026-10-13 from git history + report/report/session-log.md.)

## Layout

- `backend/main.py` — all routes: chat streaming (NDJSON), strict code-mode tool
  gating, IDE `/api/run`, settings GET/PATCH, engine endpoints, ollama setup/start
- command dispatch (2026-12-10): routes ask the engine's `verb_caps()` (exposed
  via /api/status; frontend never branches on provider name) — unsupported verbs
  return structured not_supported/error payloads ("no equivalent on <engine>"),
  /api/connect probes health under compat, POST /api/provider/test backs
  [ test connection ] + /connect, /api/disk -> free:None under compat. Frontend:
  SettingsModal has provider panel (ollama | openai_compat + base_url/key
  write-only/max_tokens + presets + [ test connection ]); device panel +
  restart gated to provider==ollama; ModelHub read-only via canPull; /help
  annotates; /eject //connect print the engine's line; new chats birth-pin
  provider+provider_base_url (ollama stays NULL).
- `backend/launch_profiles.py` — GUI launch profiles (2026-12-10): presets
  llamacpp (finds llama-server + scans ~/models,~/Downloads,~/.cache/llama.cpp
  for ggufs; `-m gguf -c ctx --port`, ctx FIXED at launch) / lmstudio (`lms
  server start`, fire-and-forget) / custom user profiles (settings key
  `launch_profiles`, {name,command,cwd,url}, `{port}` gets a free port).
  Spawned procs: same discipline as ollama's — atexit kill-on-close,
  /eject stops them under compat (user-started servers untouched).
  **Aux GGUF detection (2026-12-19):** `_gguf_kind(path)` classifies a .gguf
  as model | mmproj | mtp (filename + GGUF header metadata); `find_ggufs()`
  returns MODEL files only (the picker never lists aux files).
  `detect_aux(model_path)` finds the mmproj/mtp that belong to a model:
  scan the model's own directory, rank by stem-token overlap (exact stem
  match > shared tokens > lone candidate in the folder). Launch appends
  `--mmproj <path>` and `--spec-type draft-mtp --spec-draft-model <path>`
  when detected AND the persisted toggle is on — settings
  `launch_llamacpp_mmproj` / `launch_llamacpp_mtp` (default ON, absent =
  enabled; PATCH /api/settings). `options()` exposes per-model `aux` +
  the two enabled flags; SettingsModal shows "mmproj — <file>" / "mtp —
  <file>" toggles under the llama.cpp launcher. Harness:
  report/report/repro-llamacpp-aux.py (22 checks).
  **Context labels (2026-12-19, commit b5c1e4a):** TWO numbers, never
  conflate them. `server_context` = llama.cpp /props
  default_generation_settings.n_ctx (the launch `-c` window, e.g. 8192);
  `max_context` = the model's TRAINED window read from the GGUF header
  (`<arch>.context_length`, e.g. 131072) via `gguf_context_length()`,
  with /v1/models `context_length`/`n_ctx_train` as fallback for
  non-llama.cpp servers. `/api/model/ctx` and `/api/model/caps` return
  both; SettingsModal labels "trained 128k" + a separate "// server
  context: 8k (llama.cpp -c …)" line and warns only above the trained
  window. `registry.reset_cache()` on a compat_max_tokens PATCH +
  `get_engine()` re-syncs `max_tokens_default` on the cached instance —
  the 512 cap used to survive a settings change (that was the gemma
  truncation).
  Routes: GET /api/provider/launch/options, POST /api/provider/launch
  (auto-saves compat_base_url when provider is openai_compat; runs in a
  worker thread — never touch the uvicorn loop from it),
  /api/provider/launch/stop. verb_caps.start/stop go DYNAMIC for
  openai_compat (detection / has_spawned). ChatView empty state + settings
  compat panel render launch buttons from status.launch / options.
  Harness: report/report/repro-engines-launch.py.
- Tool TIERS (2026-12-10): casual mode arms the read/compute tier —
  read_document, request_resources, run_python AND run_shell (sandboxed
  bash, no workspace access); ws_* + builders stay build-only. The armed
  gate in the chat loop REFUSES non-armed tools (a leaky model calling
  ws_write in casual gets a one-line "switch to build mode" refusal, not
  execution). Casual system prompt gains a compute-guidance line (run
  numbers, don't guess). The mode flag is product intent; the SANDBOX is
  the safety boundary. Harness: report/report/repro-casual-tools.py.
- llama.cpp one-click installer (2026-12-10, user's hardware-table): when
  the empty state has no llama-server, `[ install llama.cpp — <build> build ]`
  appears (LlamaCppInstall.jsx, same streaming contract + retry bridge as
  the Ollama installer; route POST /api/engine/install/llamacpp; module
  backend/engine_installer.py). Build picked by detect_gpu(): NVIDIA ->
  cuda on Windows / vulkan on Linux (no CUDA prebuilt asset there), Arc/
  Radeon -> vulkan, iGPU with total RAM >= 8 GB (UMA ~= half => user's
  4 GB threshold) -> vulkan, else cpu. Downloads the newest matching
  release asset from ggml-org/llama.cpp into DATA_DIR/bin (find_llama_server
  scans it), unpacks, chmod +x, runs `llama-server --version` as the gate.
  gpumon sees nothing on xe-driver iGPUs -> _pci_gpus() sysfs/lspci fallback.
  Harness: repro-engine-install.py (decision table + asset matching +
  unpack flow; no network in tests).
- Frontend (2026-12-10): /build nudge (artifact-y casual asks get a
  [ switch to /build & resend ] banner — NUDGE_RE in App.jsx, never fires
  on compute asks), /purge with a click-to-confirm banner (typed
  `/purge confirm` also works; settings/models untouched), and the
  top-left chat title is click-to-rename (same store path as /rename,
  titled_manually blocks auto-title).
- /term (2026-12-10): user's own shell in the right pane — routes
  POST /api/term/open (NDJSON stream, one session, replaces on re-open;
  starts in workspace.project_dir() -> root -> $HOME), /api/term/input
  (raw keystrokes + TIOCSWINSZ resize), /api/term/close. Frontend
  TermPane.jsx (@xterm/xterm, already a dep) with serialized input fetches.
  HARD RULE: the terminal is USER-ONLY, never a model tool — TOOLS has no
  term surface, nothing the model writes can reach it; keep it that way.
  Harness: report/report/repro-engines-term.py.
- `backend/engines/` — provider abstraction (2026-12-10): `base.py` (Engine ABC,
  chunk contract, NotSupportedError verb defaults), `ollama_native.py` (delegates
  to ollama.py — behavior unchanged), `openai_compat.py` (ONE adapter for every
  /v1 server: llama.cpp/LM Studio/vLLM/SGLang/Strata/PolyStrata; reasoning +
  inline <think> -> <think>-wrapped deltas, tool-call fragments -> decoded
  calls, 429/503 busy retry, usage->stats), `registry.py` (`provider` setting;
  per-chat conversations.provider/provider_base_url columns pin a chat).
  NOTE: `engine` settings key REMAINS the Ollama device selector
  (auto|cpu/gpu + engine_vulkan/engine_igpu) — `provider` is the new server key
  (ollama | openai_compat) with compat_base_url/compat_api_key (never echoed)
  /compat_max_tokens. Harness: `report/report/repro-engines-adapter.py`.
  `compat_max_tokens` is a LIVE setting: 0 = omit max_tokens on the wire
  (server default), >0 = send it; PATCH calls `registry.reset_cache()` and
  `get_engine()` re-syncs the cached instance (a stale 512 cap survived a
  settings change — that truncated gemma replies at exactly 512 tokens).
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
- `backend/runner.py` — tool-run executor (30s timeout, 2000-line/1MB caps); also owns
  the ONE python resolver `python_exe()` (main.py's editor `python_exe` is a thin
  alias) + `child_spawn_kwargs()` (CREATE_NO_WINDOW on nt) — use both for any child spawn
- `backend/sandbox.py` — sandbox wrappers for tool runs: `wrap()` = bubblewrap
  (Linux, unchanged); `wsl_probe()`/`wsl_wrap()`/`win_to_wsl()` = WSL backend for
  Windows (bwrap inside the WSL distro; model code rides STDIN, never argv)
- `backend/ptyrunner.py` — real PTY for the IDE output terminal
- `backend/store.py` — SQLite; `PROMPT_FILENAME = "sysp.txt"` seeds
  `default_system_prompt` (with `default_system_prompt_bundled` guard so replacing
  sysp.txt re-seeds without wiping chats); `DATA_DIR` frozen-mode aware
- `frontend/src/App.jsx` — command console, mode/loadout state, stream routing
  (streamTargetRef — deltas target the streaming assistant BY ID; onTool attaches
  by role), background model eviction (`unloadInBackground`)
- `frontend/src/components/` — ChatView (markdown+math, user msg copy/edit/redo),
  EditorPane (CodeMirror 6 buffer + xterm output; was IdePane), ArtifactPane (sandboxed iframe; shows file path in workspace
  mode), ModelHub (catalog), OllamaSetup (first-run callout + troubleshooting
  bridge), SettingsModal (autosave), TitleBar (floating window controls — auto-hides
  without js_api), theme.js
- `frontend/src/clip.js` — clipboard helper (navigator.clipboard → textarea fallback)
- `sysp.txt` — BUNDLED artifact-generation system prompt ("The Editorialist-Engineer").
  SACRED: do not rewrite. Code-mode file-workflow rules live in the appended backend
  directive, never in sysp.txt.
- `frontend/dist/` is NOT committed — build before `desktop.py` after a fresh clone

## Modes & loadouts (core V2 concept)

- **casual** vs **build** mode. Per-mode loadout: model, context length, think
  on/off, system prompt (build mode appends the file-workflow directive).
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
- **Context-note rule (2026-12-19, commit 5d04a4c):** `CONTEXT_NOTE_RULE`
  (main.py) is appended to the system prompt in BOTH modes — the trailing
  `[context note — auto-attached by the system…]` / `[system note — not from
  the user…]` messages are metadata, never user input; the model must not
  mention/quote/acknowledge them. Without it a casual "Hello" came back as
  "How can I help you with your project?" (the model parroted the note).
  The OS-clock tail is now BUILD-mode only (casual has no other trailing
  message, so the note was read as user input); `get_datetime` stays in the
  everywhere tier so casual can still ask for the time. Harness:
  report/report/repro-context-note.py (9 checks).
- `/mkdir <name>` + `/cd <name>` commands; `workspace_root` + `active_project` in
  settings GET/PATCH with validation; `/api/workspace/mkdir|read|ls`.
- Model `.html` writes/edits in workspace mode auto-open/refresh the artifact
  preview with a `// preview:` line.
- Out-of-bounds ops = hard deny + the model explains in text. Approval popup is a
  parked v2 idea.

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
- **Pane divider drag:** `onPointerDown` (NOT onMouseDown — pointer capture needs a
  pointerId), `body.pane-resizing` disables iframe/pane pointer events during drag,
  width clamped to `[280, min(1200, innerWidth - 360)]`.

## Settings (autosave — no Save/Cancel)

- Text inputs debounced 500ms; dropdowns/swatches/toggles save instantly
  (`commitNow`); flush-on-unmount; `/settings` gated on boot completion.
- Defaults (`default_system_prompt` / `default_temperature` /
  `default_context_length`) persist in the settings store; new conversations inherit
  them. Do NOT create conversations with `{model}` only — that was the original bug.
- Engine selector: Auto/CPU/GPU + Vulkan checkbox, live detection (`GET /api/gpu`:
  nvidia-smi, vulkan loader, adapter names), env preview, `[ restart server ]`
  (`POST /api/ollama/restart` refuses foreign servers). `ensure_running` applies
  `engine_env()` to spawned servers.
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
/settings · /stats · /editor (/ide alias) · /eject · /connect · /web <url|query>

## Editor pane (2026-10-15 — renamed from /ide, general-purpose)

- **v2 same day:** files live in `~/Documents/.scratch` (`editor_root()`; the
  legacy APPDATA scratch is copied over once). Subpaths are first-class:
  `_editor_rel_path` validates per segment (no `..`), run cwd = the file's
  PARENT dir (sibling imports), save auto-creates parents. `/api/editor/open`
  reads a file back into the buffer (400k cap; `rel` is `as_posix()`), 
  `/api/editor/tree` = recursive listing (depth 5, 800 entries), 
  `/api/editor/mkdir` makes folders or empty files. Frontend: CodeMirror 6
  (basicSetup + per-ext lang; theme Compartment follows data-mode; Mod-s
  keymap + window ctrl+s), explorer sidebar (open / [+file] / [+dir]),
  dirty = `code !== snapshot` → `· unsaved` marker. run() reads `codeRef`.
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

- User messages render copy / edit / redo; edit + redo truncate via
  `DELETE /api/messages/{id}/following` then resend. Chat stream emits real
  `user_id` (first event) and `assistant_id` (done event) — UI must target DB ids.
- Artifact HTML block extraction is tolerant (unclosed fence, case-insensitive);
  open/download buttons render only when extraction succeeds (commit 5100c13).

## Models seen in the wild

- Linux daily driver: `ornith-1.5:9b` (ollama library; qwen35 base, 9B, 262k ctx,
  Q4_K_M; tools/thinking/vision — native tool calls work well). `deepseek-r1:1.5b`
  never emits tool_calls (content-fallback path). qwen2.5-coder:7b was removed.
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
- Distribution: github.com/pranesharp/su1ra (public), tag v0.2.0 pushed. Pending:
  v0.3.1 release + SHA256 checksums + terminal-styled landing page wired to
  `releases/latest/download/Su1ra-setup-x64.exe`.

## Parked / someday (from report/report/fplan.md)

- In-chat allow/disallow popup for out-of-bounds ops (pausable agentic loop)
- /mkdir scaffolding contents · history-stripping of superseded artifacts ·
  preview scroll/slide-state preservation · frameless chrome revisit ·
  real .pptx path (python-pptx) — (WSL execution backend toggle: DONE — shipped
  2026-10-16, see the "WSL sandbox backend" bullet under Platform notes)

## Arch/Linux fresh-machine setup (learned 2026-10-13)

- System needs: gtk3, webkit2gtk-4.1, python-gobject (pacman). The venv hides system
  site-packages by default, so `import gi` fails inside .venv even with python-gobject
  installed — bridge it: echo "/usr/lib/python3.14/site-packages" >
  .venv/lib/python3.14/site-packages/system-gi.pth (or create the venv with
  --system-site-packages). Verify: `gi.require_version('WebKit2','4.1')` imports.
- Desktop boot sequence in the log: backend ready → ollama detected → ollama ready.
- Engine install via in-app flow proven on this machine: real 1.44 GB stream, extract,
  spawn from <app>/ollama/bin/ollama; models in ~/.ollama survive engine removal.

## NEXT SESSION STARTS HERE (2026-12-10 handoff — multi-engine v0.3.3 SHIPPED + committed `70a0339`)

- **v0.3.3 is the multi-engine release.** Su1ra now runs ANY local inference
  server, not just Ollama. Read `report/report/session-log.md` section
  "Su1ra work session — 2026-12-10" for the full account; `fplan.md` has the
  per-feature boxes. The short version:
  - `backend/engines/` — base chunk contract + registry + `ollama_native`
    (wraps ollama.py) + one generic `openai_compat` for every /v1 server
    (llama.cpp, LM Studio, vLLM, Strata, tqLLM…). Settings key is
    **`provider`** (`ollama|openai_compat`) — NOT `engine` (that key already
    means the Ollama device selector; deliberate spec deviation, documented).
  - Per-chat provider pinning; `verb_caps` on /api/status drives ALL
    provider-aware UI (the frontend never branches on provider names);
    unsupported verbs answer `// … has no equivalent on <engine>`.
  - `backend/launch_profiles.py` — GUI-start servers: llamacpp preset (GGUF
    scan, free-port, ctx fixed at launch), lmstudio (`lms`), custom profiles
    (`{port}` substitution). Restart bug FIXED (orphaned server from a
    hard-killed session held :8080 → port drift → "never starts"; now:
    pidfiles + reclaim ours, adopt-if-answering, URL saved on spawn,
    probe rides out the 503 model-load window, launch lines show the real
    URL + model, one-click remembers the last GGUF).
  - `/term` — user's own shell in the right pane (PtySession + xterm 6).
    HARD RULE: user-only, never a model tool (asserted in the harness).
  - Casual mode arms the read/compute tool tier: read_document,
    request_resources, run_python, run_shell (bash in the SAME bwrap/WSL
    sandbox — `wsl_wrap(tail=)`); ws_* + builders stay build-only. The
    sandbox is the safety boundary, not the mode flag. Armed-tool gate
    refuses non-armed tools. /build nudge, /purge (confirm banner),
    click-to-rename title also shipped.
- **Harnesses:** 13 in `report/report/`, all passing 2026-12-10. New this
  session: repro-engines-{adapter,commands,launch,term}.py +
  repro-casual-tools.py. Run with
  `XDG_DATA_HOME=$(mktemp -d) .venv/bin/python report/report/<name>.py` —
  the XDG isolation is REQUIRED (two old harnesses redirect APPDATA, a
  Windows-only convention, and will read the REAL DB on Linux without it).
- **Release state:** Linux bundle rebuilt + verified
  (packaging/Su1ra-linux-x64.tar.gz, 260 MB, engine modules confirmed in the
  exe). **Windows installer NOT rebuilt — PyInstaller cannot cross-compile;**
  run `packaging\build-windows.bat` on the Windows box. `su1ra.spec`
  hiddenimports now includes engines.* + launch_profiles + the previously
  missing modules. README rewritten around "any local inference server".
- Machine state (Linux box): venv repaired after the folder rename
  (project 2 → project 2SUTRA broke baked venv paths — launcher-linux.sh is
  now rename-proof, calls .venv/bin/python by explicit path;
  launcher-win.bat still owes the same fix). llama-server present at
  /usr/bin/llama-server; user ran Inkling 2 Mini through the new launch path
  at ~7–9 t/s. Models change often here — never trust a stale model list.
- **Open (see fplan.md "Next up"):** launcher-win.bat rename-proofing,
  ENGINES.md (v2 spec deliverable still owed), verify the global stop button
  cancels compat streams, request_timeout setting, phase-2 remainder
  (anthropic-compat, per-engine extras, richer launch-profile form), README
  screenshots still 2026-10-06 era, GitHub release upload + Windows rebuild.
- **2026-12-19 commits on top of the release:** `5d04a4c` (llama.cpp aux
  mmproj/mtp auto-detect + attach + persistent toggles; context-note rule)
  and `b5c1e4a` (trained-vs-server context labels; compat_max_tokens cache
  reset). Both harnesses green; the live UI labels + the 512-cap fix are
  NOT yet click-verified in the running app. `repro-build-cache.py` has 6
  pre-existing failures (workspace listing on Windows harness setup) and
  `repro-engines-launch.py` 1 (stale reclaim, Windows `_cmdline` stub) —
  both predate these commits.
- **Prior-session items below are historical** (web batch shipped; the
  splitThinking fix and the MiniCPM think-leak story are background reading).
- User communicates goals + discusses before builds. Verify UI claims by
  clicking the live app (backend serves built UI on :8000) — API-level green
  does not prove the pane rendered.
