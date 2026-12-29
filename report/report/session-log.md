# Su1ra work session — 2026-10-06 → 10-07

## Shipped this session (all in working tree, uncommitted)

1. **Startup = fresh casual desk** (`frontend/src/App.jsx` boot)
   - No chat auto-opened; history stays in `/chats`. Casual loadout preselected.
   - `/casual` command (shared `leaveCodeMode` path with `/code`-off).
   - `/modes` command: mode + effective model (both loadouts) + ctx/think/tools/sysprompt/engine.
   - Header shows `· casual/code · model: … · think: …`.
2. **Settings autosave** (`SettingsModal.jsx`, `App.jsx saveSettings`)
   - No Save/Cancel. Text inputs debounced 500ms; dropdowns/swatches/toggles/checkbox save instantly (`commitNow`) so closing the window can't lose picks.
   - Flush-on-unmount for pending saves. `/settings` gated on boot completion.
3. **Loadout persistence investigation**
   - DB had zero `loadout_*` keys → picks never reached backend (pre-fix close-cancel + resync-wipe, both removed).
   - Retest pending: pick models → check `/api/settings` → restart → re-check.
4. **Light mode** (`theme.js`, `IdePane.jsx`)
   - Brightness 115→140 crossfades dark palette to warm paper + flips text vars; `data-mode` on `<html>`; xterm follows via observer. Verified in node.
5. **`/eject` kills `llama-server.exe` too** (`backend/main.py`); friendly load-failure errors (`backend/ollama.py friendly_load_error`, verified against the real 500 text).
6. **Unload-on-mode-switch** (`POST /api/models/unload` via `keep_alive: 0`, verified live)
   - Only when loadout models differ, only on mode switches (never `/newchat`/boot). Confirmation line shows `· unloaded <model>`.
7. **Onboarding**: extraction hint in `OllamaSetup` (accent), empty-home new-user line, post-install next-steps panel, `/connect` next-steps append.
8. **Engine selector** (`/settings`, after pull-models)
   - Auto / CPU / GPU + Vulkan checkbox (Intel/XPU, experimental) + live detection (`GET /api/gpu`: nvidia-smi, vulkan loader, adapter names) + env preview + `[ restart server ]` (`POST /api/ollama/restart`, refuses foreign servers with instructions).
   - This box: no CUDA, Vulkan present, `Intel(R) Graphics` → env `OLLAMA_IGPU_ENABLE=1 OLLAMA_VULKAN=1`.
   - `ensure_running` applies `engine_env()` to spawned servers. `/modes` shows engine.

## Verification done
- Backend round-trips via ASGI scripts (settings/PATCH/GET, bg persist, engine validation 422, unload 200/false, OOM mapping): all pass.
- `theme.js` blend math in node: identity@100, 0→black, full paper@140.
- Every installer verified by grepping the bundled JS for feature strings.
- Installers in `packaging/output/Su1ra-setup-x64.exe` (latest 4:40 AM; earlier 8:49 PM, 9:05/9:14 PM, 3:20/3:58/4:18/4:26/4:30 AM).

## Open / parked
- Brightness-slider "stopped working" report: backend + bundle verified fine; waiting on symptom detail (drag vs persist vs missing).
- Loadout retest (above) + sysp retest in fresh casual chat.
- Pre-existing chats carry baked `think:'off'` (test think behavior on new chats).
- `report/` (this file, screenshots) is untracked — delete or gitignore before committing; it does NOT ship in the installer (only `frontend/dist`, ico, svg, sysp.txt are bundled).

## Key paths
- DB: `%APPDATA%\su1ra\app.db` · UI dist: `frontend/dist` · Installer: `packaging/output/Su1ra-setup-x64.exe`
- Run from source: `.venv\Scripts\python desktop.py` · Dev loop: `uvicorn main:app` (backend/) + `yarn dev` (frontend/, http://localhost:5173)

---

# Su1ra work session — 2026-10-08 → 10-09 (frameless, theme flash, llama leak, workspace v1, 0.3.0)

## Custom window border — attempted, bisected, REVERTED
- Goal: frameless + own 1px border + header-embedded min/max/close (`WindowApi` over js_api, `TitleBar.jsx` controls, `.window` border CSS, hwnd `WS_THICKFRAME` re-add for edge-resize).
- Result: intermittent black window + "not responding", 5x Application Hang in event log. Window sometimes never created (zero hwnds, backend fine).
- Bisect (all in `%TEMP%/opencode`, app untouched): probe v1 bare frameless OK, v2 (+min_size/big window/4-method api/fetch poller/import storm) OK, v3 (+real running uvicorn) OK. No deterministic trigger — flaky race in pywebview 6.2.1 (latest, no upgrade available) WinForms frameless init on this machine.
- Mitigations tried first (kept, all good hygiene): splash self-navigates via JS poller (no `load_url`/`evaluate_js` from worker threads), `PostMessage` icon (was `SendMessage`), resize-hack thread removed.
- Reverted to native frame; `WindowApi`/frameless scaffolding removed, notes left in `desktop.py`. `WindowControls` auto-hides without js_api (gates on `api.minimize` presence). Custom chrome parked until newer pywebview or different shell.

## Theme flash on startup — FIXED
- Cause: React booted hardcoded crimson/100/100, applied saved values only after 4 boot fetches. User DB: teal `#14b8a6`, brightness 0, contrast 150 — very visible flash.
- Fix: `serve_index()` in `backend/main.py` stamps `window.__SU1RA_THEME__` into served `index.html`; `readInjectedTheme()` in `theme.js` seeds initial state. First paint is already correct. Verified against real DB output.

## llama-server.exe leak on close — FIXED (proven live)
- Cause: `stop_spawned()` killed only `ollama serve` parent; Windows orphans `llama-server.exe` workers (3.3 GB seen). Crash-orphans then made later sessions skip cleanup ("already running").
- Fix (`backend/ollama.py`): spawned servers go in a kill-on-close Job Object (exact 144-byte extended-limit struct — basic class rejected with err 87), plus scoped child-reap by parent PID after terminate, plus posix killpg path.
- Validated: grandchild survived parent death with job open, died on job close, zero strays. No llama-server running now.

## Workspace v1 (code mode file work) — BUILT, needs restart to test
- `backend/workspace.py` (new): root boundary (`~/Documents/su1ra_projects` default) + `safe_join` (resolve+symlinks), `ls/read/write/edit/mkdir`, root-relative mkdir/cd, project-relative file tools. NO delete tool by design. 19/19 boundary tests pass.
- `main.py`: 5 tools in kit, **strict code-mode gating** server-side (`body.tools and body.code_mode`; \`\`\`python auto-arm in casual removed), run_python cwd = project dir, `workspace_root`/`active_project` in settings GET/PATCH + validation, `/api/workspace/mkdir|read|ls`.
- Frontend: `/mkdir` + `/cd` commands, workspace root field in settings (commits on blur/Enter only), active-project display, `/modes` shows root/project, artifact pane shows file path + keeps tab on refresh, model `.html` writes/edits auto-open/refresh preview with `// preview:` line.
- `sysp.txt` untouched (sacred); file-workflow rules live only in appended code-mode directive. Out-of-bounds = hard deny + ask-in-text (approval popup deferred to v2).

## Backups + releases
- `su1ra_backup2/`: fresh source-only duplicate (147 files; no .venv/node_modules/3.25GB ollama/dist/report/pycache; incl .git + setup exe). Old `su1ra - lastbestbackup` renamed to `backup2/`.
- `Su1ra.lnk` shortcut created (pythonw, absolute paths, su1ra.ico) — user moved it to final spot.
- `build-windows.bat`: ISCC falls back to per-user Inno path. Installer rebuilt.
- Version bumped **0.2.0 → 0.3.0** (UI, iss, package.json/lock); installer rebuilt with it (18.3 MB). Release advice given (v0.3.0 + optional v0.2.0 fallback as GH release assets, `packaging/output/` to .gitignore) — awaiting user go.

## Open / parked
- Workspace live test pending restart: `/mkdir laplace-deck` → `/cd` → `/code` → deck as index.html; watch anchor-miss retries + one-line confirmations.
- Approval popup (v2), `/mkdir` scaffolding contents, history-stripping of superseded artifacts, preview slide-state preservation.
- Rewrite-vs-patch: sysprompt still mandates full re-emit for chat artifacts; workspace files edit in place. Revisit if anchor hit-rate disappoints.
- Ollama binary not on PATH (logs); user installs via in-app setup. `ollama/` 3.25 GB dir present in repo (gitignored).

## In-app ollama install failure (WinError 32) + setup UX — FIXED
- Root cause: `tempfile.mkstemp` fd never closed → leaked handle locked the `.download` file on Windows → cleanup `unlink` died with WinError 32, failing an otherwise good install (and orphaning a 0-byte `llama-server.exe` earlier). Proven from the exact error path, not guessed.
- Backend (`ollama_setup.py`): close the fd at once, best-effort unlinks, sweep stale `*.download` on each run.
- Frontend (`OllamaSetup.jsx`): failure no longer drops straight to error+button. New animated `// please wait, troubleshooting...` bridge (2.5s) that re-checks state -- extraction usually succeeded, so it often recovers to `[ start ollama ]` with zero re-download -- then auto-retries install once. Final button reads `try again -- it usually works`; error-without-binary now also gets a retry button (previously a dead end). Torture-tested with a locked archive: no-raise, files land, stale swept.

## Install stuck at 0% + post-install status lies -- DIAGNOSED + FIXED
- 0% was NOT slowness: 60 MB through the app's own httpx stack in 2.6 s (~23 MB/s); backend POST /api/ollama/install streams first progress events in ms (proven live); empty ollama/ dir + zero backend connections meant the request died silently before streaming.
- Frontend hardening (`OllamaSetup.jsx`): fresh AbortController per attempt, non-OK responses parsed and shown (old code swallowed bodies without trailing newline), 25 s client watchdog -- no response becomes an honest error, 0%-forever impossible by construction. MB counter (`x / 1468 MB (p%)`) so real slowness is visible (artifact is ~1.47 GB).
- Backend (`ollama_setup.py`): 90 s no-data stall watchdog on the download stream (old Timeout(None) waited forever).
- Post-install: backend error screen was a >30 s cold boot crossing the splash give-up -- splash retries bumped 120 to 240 (60 s). `[offline]` badge lying stale after background ollama start: setup box now resolves App on server rising edge (first fix missed null-to-true; corrected to fire on any observation of running). Same staleness family in model list: `refreshStatus` now reloads models too (server holds Qwen3.8-9b/4bD, gemma4:e4b, qwen3.5:4b; boot-time empty list stuck in loadouts).
- Sysprompt "not applied" was a display gap: DB holds full 9817-char default and all recent chats carry it -- but /settings showed an empty per-chat box. Modal now shows the EFFECTIVE prompt (per-chat else global default) with a labeled note. sysp.txt untouched.
- Installer rebuilt twice more (2:24, 2:52 AM) with all of the above; bundle contents verified by string greps each time. Rebuilt again 4:08 AM with auto-context.

## /code mode-switch pause -- FIXED
- Cause: the switch awaited model eviction FIRST (POST /api/models/unload, 60 s server timeout; evicting a resident 4-9b model on a pressured 16 GB iGPU box takes seconds+), then SQLite writes, with the only user-visible line dead last. Serial awaits + slowest-first + silence.
- Fix (App.jsx): optimistic switch -- codeArmed + confirmation line land instantly, fast local writes stay awaited, new unloadInBackground() fire-and-forget eviction reporting `// freed <model> from memory` only on success. Same for /casual exit. Idempotent, rapid-toggle safe.

## Stream-token hijack via positional updates -- FIXED
- Cause: stream deltas/stats appended to whatever message sat last. A mid-stream system line (the new background `// freed` note, also `// running tool` lines) hijacked following tokens into the wrong bubble, gluing text mid-line and breaking think-tag parsing (raw tags + stray copy box in the screenshot).
- Fix (App.jsx): new streamTargetRef -- deltas/stats target the streaming assistant message BY ID across done-remap and post-tool bubbles, ref cleared on finish; onTool attaches to last assistant BY ROLE. Whole bug class closed, not just the one line.

## Auto-context listing injection -- BUILT
- Cause of "I can't see your files" refusals in /code: tools were offered (Qwen3.8-4bD advertises them, verified live) but the directive was advisory and the model had never seen the directory -- prior won on a 4b. Screenshot showed zero tool attempts.
- Fix (main.py chat endpoint, code-mode only): live project listing (top-level, 60 cap, "+N more") appended to sys_prompt every turn, plus mandatory trigger sentence (MUST call ws_ls/ws_read first; greetings need no tools). No-project case injects a /mkdir+/cd guidance line instead. Best-effort, never breaks the turn. sysp.txt untouched. Verified: compiles, format shape good, block present.

---

# Su1ra work session — 2026-10-13 (image import, Tier 1)

## Shipped this session (working tree, uncommitted)

**Image import (Tier 1 of the file-import feature).** Attach images to a chat
message so a vision model can see them. Full design + checklist in
`image-import-task.md`.

- Backend: `attachments` table (files on disk under `DATA_DIR/attachments/`,
  DB holds the reference + per-conversation `idx`); `POST /api/attachments`
  (base64 JSON), `GET /api/attachments/{id}`, `GET /api/model/caps`
  (`{tools, vision}`); `ChatRequest.attachment_ids`; chat handler base64s the
  images into Ollama's `images` field and prefixes `[image N]` labels.
- `ollama.model_supports_vision` (mirrors `model_supports_tools`).
- Frontend: `[+]` button (vision-gated), drag-drop + paste, thumbnail chips
  above the composer with `[image N]` headings, thumbnails in the user bubble.
- Per-conversation numbering restarts at 1; conversation delete/clear/message
  truncation unlink the files.

## Decisions
- Storage: files on disk + DB reference (no DB bloat, files survive revisits).
- Numbering: per-conversation `img N`, label injected into message text.
- Context: inline always (images go to Ollama natively).
- No new Python deps: switched upload from multipart to base64 JSON because
  `python-multipart` isn't installed and would be a new dependency.

## Verification done
- Backend end-to-end via ASGI TestClient with a stubbed `stream_chat`:
  upload → serve → chat (2 images, labeled content) → persistence → numbering
  restart in a new conversation → file cleanup on conversation delete → non-image
  rejected (415). All pass.
- Frontend `yarn build` clean; backend `ast.parse` clean.

## Not verified (user will do)
- Live UI click-through via `desktop.py` (real vision model, real drag-drop).
- Windows boot parity (deferred by user).

## Deferred (Tier 2/3, discussed)
- Documents: PDF / Word / text / code (pure-Python parsers; inline-with-cap vs.
  retrieval-tool decision pending).
- Video: `extract_frames` tool needing ffmpeg (packaging/support risk on Windows).

---

# Su1ra work session — 2026-10-13 (document import, Tier 2)

## Shipped this session (working tree, uncommitted)

**Document import (Tier 2).** Attach PDF / Word / PowerPoint / Excel / CSV /
text / code files to a chat. Full design + checklist in
`document-import-task.md`.

- New `backend/documents.py`: `extract()` for pdf (pypdf), docx (python-docx),
  pptx (python-pptx), xlsx (openpyxl), and a generic text path for everything
  else. Lazy imports; 400k-char cap.
- **Code files need no parser** — they are text; one generic path covers every
  language. No per-language code.
- Hybrid context: ≤8k chars inlined under a `--- [doc N] ---` header; longer
  docs deferred to a new `read_document` tool (code mode) with offset/limit.
- `attachments` table gains `kind`/`text`/`meta` (+ migration); per-kind idx so
  `[image N]` and `[doc N]` never mix.
- Composer `[+]` now fades in `[ img | doc ]` SVG buttons; image option only
  when the model supports vision, doc option always.
- New deps: pypdf, python-docx, python-pptx, openpyxl (all pure-Python).

## Verification done
- Backend end-to-end via TestClient with a stubbed model: text/code inline,
  docx inline, long doc deferred + `read_document` slice works, per-kind
  numbering (image 1 / doc 1 / doc 2), images+docs together, unsupported type
  415, conversation delete removes files + rows. All pass.
- Frontend `yarn build` clean; backend syntax clean.

## Not verified (user will do)
- Live UI: `[+]` fade-in, doc chips, drag-drop of a real PDF.
- `read_document` against a real tools-capable model (stub only).
- Windows parity (deferred).

## Deferred (Tier 3)
- Video: `extract_frames` tool needing ffmpeg (packaging/support risk on Windows).

---

# Su1ra work session — 2026-10-13 (drag & drop on Wayland/Hyprland)

## Problem
Drag & drop of files into the app did not work on the user's Hyprland (Wayland)
setup: dropping an image opened it full-screen (webview navigated to the file),
and dropping on the textarea inserted the file path.

## Root cause chain (found via `SU1RA_DEBUG=1` logging)
1. First attempt (bubble-phase `window` listeners) failed — `preventDefault`
   ran after the target's default action.
2. Capture-phase `document` listeners fixed the navigation, but the drop had
   `dataTransfer.types = ["text/uri-list","text/html"]` and `files = 0` —
   Wayland does not deliver the browser-standard `Files`.
3. `dataTransfer.getData('text/uri-list')` returns **empty** on WebKitGTK/
   Wayland, so the path is unreachable from the DOM.
4. pywebview's GTK backend DOES capture the real paths (`_dnd_state['paths']`),
   but forwards them to JS only by matching against `dataTransfer.files`, which
   is empty on Wayland — so they never arrive.

## Fix
- `desktop.py`: `NativeDrop` JS-API class with `takePaths()` that returns and
  clears `webview.dom._dnd_state['paths']`; `js_api=NativeDrop()` on the window;
  a DOM `drop` listener registered on load so pywebview captures paths at all.
- Frontend: drop handler tries `pywebviewFullPath` → `Files` → native
  `takePaths()` → `text/uri-list`, funneling all into `addFiles`.
- Backend: `POST /api/attachments/from-path` reads the file from disk (the
  webview cannot read a Wayland-dropped file); MIME inferred from extension.

## Status
- **VERIFIED LIVE** on Hyprland: dragging a screenshot attaches it as a chip.
- Windows/macOS unaffected (they use the `Files` path; the native hook is a
  no-op there).
- Debug logging stays behind `SU1RA_DEBUG=1` (prints to the backend terminal
  via `POST /api/client-log`).

---

# Su1ra work session — 2026-10-13 (wrap-up)

## Verified live by the user
- Images: attach via `[+]` and drag & drop (Hyprland/Wayland) — works.
- Documents: all formats import (picker + drop) — works.
- Esc-to-close-picker: removed as unnecessary (picker already closes on
  click-outside and on picking an option).

## Parked
- **Video import (Tier 3)** — put ON HOLD. Options and open questions captured
  in `fplan.md` (frame extraction / scene detection / whisper transcription /
  hybrid). Not started; awaiting the use case.

## File-import feature — final state
- Tier 1 (images): built + verified.
- Tier 2 (documents): built + verified.
- App-wide drag & drop incl. Wayland: built + verified.
- Tier 3 (video): parked.

---

# Su1ra work session — 2026-10-13 (web search)

## Built
- `backend/websearch.py` — DDG HTML scrape + custom search-API path
  (Brave/Serper/Tavily/SearXNG style JSON), `fetch_page()` with HTML→text
  strip + hard truncation, SSRF guard (blocks loopback/private/link-local/
  reserved/multicast, checks every resolved IP).
- `backend/main.py` — `POST /api/web/search`, `POST /api/web/fetch`;
  `search_api_url` / `search_api_key` in settings GET/PATCH.
- `frontend/src/App.jsx` — `/web <query>` (numbered results) and
  `/webf <n>` (fetch result #n, ask the model to summarize) command
  handlers; `lastSearchRef` (in-memory, per-conversation); settings
  load/save wiring for the two search fields.
- `frontend/src/api.js` — `webSearch`, `webFetch`.
- `frontend/src/components/SettingsModal.jsx` — "Web search" section with
  Search API URL + key inputs (autosaved like the rest).
- `backend/requirements.txt` — added `beautifulsoup4==4.15.0`.

## Design
- `/web` and `/webf` are standalone commands (Option A), not tool calls —
  so they work with any model, no tool-use support required.
- `/webf` does the fetch itself and hands the page text to the model to
  summarize; no tool round-trip.
- Search results are NOT persisted (in-memory per session, keyed by conv).

## Important finding — DDG now rate-limits scrapes
- `html.duckduckgo.com/html/` answers scripted requests with **HTTP 202**
  and a JS challenge shell (no `result__a` anchors) after the first hit.
- Fixed: `_ddg_search` now detects 202 / missing anchors and raises a clear
  `WebError` ("DuckDuckGo is rate-limiting this machine — set a search API
  URL in /settings ...") instead of silently returning an empty list.
  The empty list previously looked like "no matches" and hid the cause.
- The custom-API path is therefore the reliable option; verified against a
  local mock JSON endpoint (returns title/url/snippet correctly).

## Verified
- Settings round-trip for `search_api_url` / `search_api_key` (PATCH→GET).
- SSRF guard still blocks `http://127.0.0.1:...` on `/api/web/fetch` (502).
- Custom search API returns parsed results (mock server).
- DDG throttle now surfaces as a 502 with an actionable message.
- `yarn build` passes with the new App.jsx / api.js / SettingsModal.jsx.

## Not yet verified live
- End-to-end `/web` → `/webf` in the running app (needs `python desktop.py`).
- DDG scrape may still succeed from a fresh IP / after cooldown; the
  custom-API fallback is the dependable path.

---

# Su1ra work session — 2026-10-13 (web search captcha flow)

## Context
`/web` scrapes DuckDuckGo (the hacky no-key fallback); if the user sets a real
search API URL in /settings, that is used instead. DDG rate-limits scrapes and
serves a bot challenge (HTTP 202) instead of results.

## Built
- **Captcha detection**: `websearch.CaptchaRequired` raised on the 202/challenge
  shell; `/api/web/search` returns **409** so the frontend can react.
- **No-internet**: `websearch.NoInternet` raised on ConnectError/ConnectTimeout;
  endpoints return **503**; the command prints "no internet connection".
- **In-app prompt**: on 409 the app shows a `[ solve captcha ]` bar with the
  message "we need you to confirm you're human so we can proceed".
- **Native popup**: `desktop.py` `Su1raBridge.solveCaptcha()` opens a real
  DuckDuckGo window (DDG sends `X-Frame-Options: SAMEORIGIN`, so it CANNOT be
  embedded in the app UI — a top-level window is the only option). On close it
  reads `window.get_cookies()` and POSTs them to `/api/web/cookies`.
- **Cookie reuse**: `websearch` keeps the DDG cookies in memory and sends them
  on subsequent scrapes.
- `js_api` is now a single `Su1raBridge` object (pywebview takes one) exposing
  both `takePaths` (Wayland DnD) and `solveCaptcha`.

## Verified (backend, stubbed)
- Cookie storage + `Cookie:` header assembly ✅
- Captcha → 409 ✅ · no-internet → 503 (search and fetch) ✅
- Frontend build clean; python syntax clean ✅

## Not verified (needs the user)
- Live: `/web` with no API → if DDG challenges, the `[ solve captcha ]` bar
  appears → click → popup opens → solve → close → `/web` again passes.
- Whether the DDG clearance cookie actually unblocks the scrape (depends on DDG).

## Notes
- The scrape remains the no-key fallback; a real search API in /settings is the
  dependable path. Brave is best-supported by the response parser; Serper/Tavily/
  SearXNG are best-effort; Google's official API is not supported.
- Probe kept at `report/report/captcha-probe.py` (standalone second-window +
  get_cookies() check).

---

# Su1ra work session — 2026-10-13 (web search rework; captcha flow removed)

## What the live test proved
The captcha/cookie flow does NOT work:
- `get_cookies()` returned 0 cookies (window torn down before read; polling
  didn't help either).
- DDG's block is `anomaly.js` — a JS/fingerprint bot check, NOT a human captcha.
- Searching worked only while the browser window was open, and needed a fresh
  confirmation for EVERY query.

Conclusion: fighting DDG's bot detection is unwinnable. Removed the whole
captcha/cookie machinery (desktop.py bridge, /api/web/cookies, frontend bar).

## Also found
`/webf 1` on premierleague.com returned only 20 chars ("Skip to main content")
— the page is JS-rendered, so a plain HTTP fetch gets an empty shell. Now
detected: if extracted text < 200 chars, `/webf` reports the page is
JavaScript-rendered instead of handing the model nothing.

## New design
- **API is the real path** (unchanged: configured API wins).
- **Free scrape = best-effort fallback**, now multi-target:
  DDG → DDG Lite → Mojeek → Startpage (first that returns results wins).
- **If the API returns 429/402/403 (rate limit/quota)** → the app shows a
  `[ try free scrape ]` button; clicking re-runs the query with
  `force_scrape: true`.
- **No internet** → "no internet connection" (503).
- **All scrapers blocked** → 409 with a message pointing at the API setting.

## Verified (backend, stubbed)
- rate-limited API → 429 ✅ · force_scrape bypasses API ✅
- all scrapers blocked → 409 ✅ · JS-rendered page → 502 with clear message ✅
- Frontend build clean; python syntax clean ✅

## Not verified (needs the user)
- Whether any scrape target answers on their machine/IP (from the dev sandbox
  every target was bot-walled: Mojeek 403, Startpage no parseable results,
  searx.be "Verifying your browser", lite.DDG 202, Brave 429).
- The `[ try free scrape ]` button end-to-end.

## Honest state
The free scrape is unreliable by nature. A configured search API is the only
dependable path; the scrape is a convenience that may or may not work.

---

# Su1ra work session — 2026-10-13 (final: /web becomes an in-app browser)

## Decision
After the scrape and captcha approaches both proved unworkable, the user
replaced the whole `/web` feature with an **in-app browser pane** (Option C:
"generalish browser"). This sidesteps bot detection entirely — no API, no key,
no scraping.

## What was DELETED (all search machinery)
- `backend/websearch.py` (whole module — scrapers, custom-API search, fetch_page,
  SSRF guard). NOTE: this file was untracked in git, so it is NOT recoverable
  from git history.
- `backend/main.py`: `import websearch`, `WebSearchRequest`/`WebFetchRequest`,
  `POST /api/web/search`, `POST /api/web/fetch`, and the
  `search_api_url`/`search_api_key` settings handling (GET + PATCH).
- `frontend/src/api.js`: `webSearch`, `webFetch`.
- `frontend/src/App.jsx`: the `/webf` handler, `lastSearchRef`, `scrapeOffer`
  state + bar, search settings state/props.
- `frontend/src/components/SettingsModal.jsx`: the whole "Web search" section.
- `frontend/src/index.css`: orphaned `.captcha-bar`/`.captcha-text`.

## What was ADDED
- `frontend/src/App.jsx`: `ENGINES` map (google/brave/ddg/yandex/bing) + `toUrl()`
  (URL vs query detection); browser state (`browserUrl`, `browserHistory`,
  `browserIndex`, `browserEngine` default `bing`); helpers `openBrowser`,
  `browserNavigate`, `browserBack`, `browserForward`, `browserClose`.
  `/web <arg>` → `openBrowser(toUrl(arg, engine))`; `/web` → engine home.
- `frontend/src/components/ArtifactPane.jsx`: browser view (back/forward/refresh,
  engine `<select>`, URL input, open-externally, close; sandboxed iframe;
  `.browser-note` hint) rendered when `browserUrl` is truthy. Artifact
  preview/code view preserved verbatim.
- `frontend/src/index.css`: `.browser-bar`, `.browser-engine`, `.browser-frame`,
  `.browser-note`.

## Known limitations (by design, not bugs)
- **Google / Brave / DDG block framing** (`X-Frame-Options: SAMEORIGIN` /
  `frame-ancestors 'self'`) — the pane shows a hint and `[ open externally ]`.
  Bing and Yandex frame fine, hence Bing is the default engine.
- **URL bar goes stale after in-iframe navigation** — cross-origin, the parent
  cannot read the iframe's current URL. Refresh reloads the last known URL.
- **No "AI reads the page" anymore** — `/webf` is gone. If wanted, re-add as a
  `[ send page to chat ]` button in the browser bar (would need a fetch endpoint
  back).

## Verified
- `yarn build` clean (2.44s) ✅
- `backend/main.py` parses + imports clean ✅
- Zero dangling references to the deleted symbols ✅
- Pane guard preserved so `/ide` (the python IDE fallback) still works ✅

## Not verified (needs the user)
- Live: `/web python decorators` → pane opens with Bing results; clicking a
  result loads it; `[ open externally ]` on a blocked site.

---

# Su1ra work session — 2026-10-13 (in-app browser pane)

## What was built
`/web` is now an in-app browser in the existing right-hand split pane (the one
that hosts the artifact preview and the python IDE).

- `/web <query>` → pane opens at the selected engine's results
- `/web <url>` → opens that URL directly
- Pane: URL bar, back/forward/refresh, engine picker (Google/Brave/DDG/Yandex/Bing,
  default Bing), sandboxed iframe, `[ open externally ]`.

## Page badge + summarize
- `POST /api/page/info` probes a URL (frameable? fetchable? html vs js) and drives
  a badge in the browser bar: `✓ html` / `✗ js` / `✗ blocked`.
- Blocked pages (X-Frame-Options) show a notice + `[ open externally ]` instead of
  a blank iframe.
- HTML pages get a `[ summarize page ]` button at the bottom of the pane.
  `POST /api/page/summarize` fetches the page, strips HTML (BeautifulSoup), caps at
  12k chars, and returns the text; the frontend injects it as a user message and
  the model summarizes. JS-shell pages (e.g. reddit.com) → 502 with a clear message.

## Deleted (dead ends from earlier in the session)
- `backend/websearch.py` (DDG/multi-target scraping), `/api/web/search`,
  `/api/web/fetch`, `/api/web/cookies`, the search-API settings box, `/webf`,
  and the whole captcha/cookie flow.

## Findings worth keeping
- **Most big sites block framing.** Measured: only 3 of 14 sampled sites frame
  (Wikipedia, Bing, Yandex ok; GitHub/Reddit/StackOverflow/YouTube/BBC/arXiv/NYT/
  Google/Brave/DDG all send X-Frame-Options or frame-ancestors). Hence the badge
  + `[ open externally ]` escape hatch.
- **Framing and fetchability are independent.** GitHub blocks framing but its HTML
  still yields ~9.5k chars of text, so `[ summarize page ]` works on it anyway.
  Reddit is a true JS shell → not summarizable.
- **There is no free, reliable web search API.** DDG has no official search API
  (its Instant Answer API returns empty for scripted requests and only ever gives
  topic summaries, not result links); Google/Bing/Brave/Serper/Scrapingdog/Yandex
  are all paid. This is why the search-API + scrape approach was abandoned in
  favour of the browser pane.

## Status
- Built + backend-verified (page info, summarize, JS guard, bad-url 400).
- Frontend build clean; backend syntax clean.
- Live UI verification pending (user runs desktop.py).

---

# Su1ra work session — 2026-10-13 (in-app browser: link clicks)

## Reported failures (in order)
1. `/web laplace` → Bing loads in the pane, but clicking a result opened **Firefox**.
2. After removing `allow-popups` from the iframe sandbox → **nothing opened at all**
   (not even Firefox). Reverted.
3. After setting `OPEN_EXTERNAL_LINKS_IN_BROWSER = False` → Bing still loads, but
   clicking a link **does nothing**.

## Root cause (confirmed in pywebview source, not guessed)
`webview/platforms/gtk.py` connects `decide-policy`, `load_changed`,
`drag-data-received`, `resource-load-started` — but **never connects the WebKitGTK
`create` signal**. `create` is what WebKit emits when a page requests a NEW WINDOW,
which is exactly what `target="_blank"` does — and **all Bing/Google result links
are `target="_blank"`**.

So:
- `OPEN_EXTERNAL_LINKS_IN_BROWSER = True` (default) → pywebview's `decide-policy`
  sees `_blank` → `webbrowser.open()` → **Firefox** (failure 1).
- `= False` → pywebview calls `self.load_url(uri)`, but for a sandboxed iframe the
  new-window request arrives via `create`, which nobody handles → WebKit's default
  is to do nothing → **no navigation** (failure 3).

Verified: `WebKit2.WebView` has a `create` signal (`GObject.signal_lookup` → 178),
and connecting a handler that returns `None` works.

## Fix
`desktop.py`: `_install_new_window_handler()` connects the WebView `create` signal
on `window.gui.webview` and returns `None`, telling WebKit to load the request in
the existing view. Registered on `window.events.loaded`. Prints
`[su1ra] new-window handler installed`.

Also kept: `webview.settings['OPEN_EXTERNAL_LINKS_IN_BROWSER'] = False` (so the
`decide-policy` path doesn't send `_blank` to the system browser either), and the
iframe sandbox back to `allow-scripts allow-same-origin allow-forms`.

## Status
- Cause confirmed in pywebview source; handler connects successfully in isolation.
- **NOT verified live** — cannot run WebKitGTK from the agent environment. Needs a
  user run: `/web laplace` → click a result → should load in the pane.

### Follow-up: handler didn't attach (`no native webview found`)

First attempt used `window.gui.webview`, which is **not set on the GTK backend**
(`window.gui` is only assigned in `Window._initialize`, and the GTK path never
goes through it for this). Live run printed `no native webview found`.

Correct path: pywebview's GTK backend registers each view in a class-level dict —
`BrowserView.instances[window.uid] = self` (gtk.py:72), and the first window's uid
is `'master'` (`__init__.py:377`). So:

```python
from webview.platforms.gtk import BrowserView
browser = BrowserView.instances.get(window.uid)   # or any entry as fallback
browser.webview.connect("create", on_create)
```

Verified: `BrowserView.instances` is a dict; `WebKit2.WebView` has the `create`
signal; the connect call succeeds. Live verification still pending.

### Follow-up 2: handler installed, but clicks still did nothing

Live run: `[su1ra] new-window handler installed` appeared, and typing a URL into
the pane's address bar DID load the page — so the iframe and the pane are fine;
only the `_blank` click path was dead.

Cause: returning `None` from the `create` handler tells WebKit "no new view", and
WebKit then **drops the navigation** instead of reusing the current view.

Fix: read the URI off the navigation action and load it explicitly in the existing
view:

```python
def on_create(view, action):
    uri = action.get_request().get_uri()
    if uri:
        view.load_uri(uri)
    return None
```

Verified: `WebKit2.NavigationAction.get_request`, `URIRequest.get_uri` and
`WebView.load_uri` all exist. Live verification pending.

### Follow-up 3: ROOT CAUSE FOUND (probe evidence)

`report/report/link-probe.py` logs every navigation signal. With the sandbox at
`allow-scripts allow-same-origin allow-forms` (no `allow-popups`), clicking a
result produced:

```
DECIDE-POLICY  frame= None  uri= about:blank      <- URL stripped
(no CREATE at all)
```

With `allow-popups` restored:

```
DECIDE-POLICY  frame= _blank  uri= https://www.bing.com/ck/a?...wikipedia...
CREATE fired   uri= https://www.bing.com/ck/a?...wikipedia...
```

**Cause:** without `allow-popups`, WebKitGTK discards the new-window request —
the URI becomes `about:blank` and the `create` signal is never emitted. So every
`create`-based handler was dead code, which is why four attempts changed nothing.

**Fix (final):**
- iframe sandbox: `allow-scripts allow-same-origin allow-forms allow-popups`
  (restored — it is what CARRIES the URL, not what escapes to Firefox).
- `desktop.py`: `OPEN_EXTERNAL_LINKS_IN_BROWSER = False` (stops the
  `decide-policy` path from sending `_blank` to the system browser).
- `desktop.py`: `create` handler loads the URI in the existing view.

Note: Bing wraps result links in a redirect (`bing.com/ck/a?...&u=a1<base64>`),
so the pane loads the redirect URL and Bing forwards to the destination. That is
normal and works in a browser.

Verified: probe shows CREATE firing with the real URL; built bundle contains the
restored sandbox string. Live app verification pending.

### Follow-up 4: link loaded, but replaced the WHOLE app

After the sandbox fix, clicking a result loaded the page — but in the **top-level
webview**, replacing Su1ra entirely. Cause: `on_create` called
`view.load_uri(uri)`, and `view` is the MAIN WebView (the app itself), not the
pane's iframe.

Fix: don't navigate the webview at all. Hand the URL to the frontend and let it
point the pane's iframe at it.

- `desktop.py`: `on_create` now calls
  `view.evaluate_js("window.__su1raOpenInPane && window.__su1raOpenInPane(<json>)")`
  (added `_js_str` helper using `json.dumps` for safe embedding; added
  `import json`).
- `App.jsx`: `window.__su1raOpenInPane(url)` opens the pane, pushes history and
  sets `browserUrl` — same path the address bar uses.

Verified: build clean, `__su1raOpenInPane` present in the bundle, `desktop.py`
parses. Live verification pending.

### Follow-up 5: app still replaced — `create` return type

`evaluate_js` fired but the app was still replaced, because `on_create` **returned
None**. Checked the signal's real signature:

```
GObject.signal_query(signal_lookup('create', WebKit2.WebView))
  -> return type: GtkWidget
```

So `create` expects a **widget**. Returning `None` = "no widget supplied" →
WebKit falls back to its default, which navigates the main webview (replacing the
app). That is the whole bug.

Fix: return a **throwaway `WebKit2.WebView()`** that is never shown. That satisfies
the signal, suppresses the default navigation, and the URL has already been handed
to the frontend for the pane.

Verified: `WebKit2.WebView()` is a `Gtk.Widget`; `desktop.py` parses; the handler
returns `WebKit2.WebView()` and still calls `evaluate_js`. Live verification pending.

### Follow-up 6: `create` approach crashed — switched to `decide-policy`

Two errors from the `create` approach:
1. `'WebView' object has no attribute 'evaluate_js'` — that is a pywebview method;
   the raw WebKit2 WebView uses `run_javascript()`.
2. **Hard crash**: returning a bare `WebKit2.WebView()` from `create` aborts WebKit
   with `std::optional<WebCore::WindowFeatures>` assertion (core dump, app hung).

So the `create` signal is a dead end. Switched to **`decide-policy`**, which the
probe showed fires with `frame=_blank` and the real URL:

```python
def on_decide_policy(view, decision, _dtype):
    if isinstance(decision, WebKit2.NavigationPolicyDecision):
        action = decision.get_navigation_action()
        if action.get_frame_name() == "_blank":
            uri = action.get_request().get_uri()
            if uri:
                view.run_javascript("window.__su1raOpenInPane && window.__su1raOpenInPane(<json>)")
            decision.ignore()      # cancel top-level nav -> app not replaced
            return True
    return False
```

This mirrors what pywebview's own `on_navigation` does, except it routes to the
pane instead of `webbrowser.open()`.

Verified: all APIs exist (`NavigationPolicyDecision.ignore`,
`get_navigation_action`, `NavigationAction.get_frame_name/get_request`,
`URIRequest.get_uri`, `WebView.run_javascript`); `desktop.py` parses; no `create`
hook and no `WebKit2.WebView()` return remain. Live verification pending.

---

# Su1ra work session — 2026-10-13 (SESSION END — browser pane unresolved)

## Outcome
`/web` in-app browser pane: **partially working, one bug unresolved.**

Works: pane opens, search results render, address bar loads pages, badge /
`[ open externally ]` / `[ summarize page ]` all render.

Broken: **clicking a result link loads the page in the WHOLE app** (replaces
Su1ra) instead of in the pane.

## Handover
Full context, the root-cause chain, all 7 failed attempts and suggested next
debugging steps are in **`report/report/browser-pane-debug.md`** (written for the
next session). Also listed in `fplan.md` under Parked / someday.

## Key finding to carry forward
`allow-popups` in the iframe sandbox is what **carries the URL** on a
`target="_blank"` click. Without it WebKitGTK strips the URI to `about:blank` and
never emits `create`. It is NOT the flag that escapes to Firefox — that is
`OPEN_EXTERNAL_LINKS_IN_BROWSER`. (Established with `report/report/link-probe.py`.)

## Also completed this session (earlier, verified)
- Tier 1 images + Tier 2 documents + app-wide drag & drop (incl. Wayland) — built,
  user-verified.
- Esc-to-close-picker — removed as unnecessary.
- `/web` search-API + scrape + captcha machinery — removed; replaced by the pane.
- Video import (Tier 3) — parked in `fplan.md`.

---

# Su1ra work session — 2026-10-13 (late) — browser pane RESOLVED + 3 follow-ups

Verification: #1 user-verified; #2/#3 user-accepted ("great"); #4 and #5 verified
by build/TestClient only — live click-through pending user test.

## 1. Pane link clicks replaced the whole app — FIXED (user-verified)
Root cause (confirmed in pywebview source): pywebview connects its own
`decide-policy` handler (`webview/platforms/gtk.py:207`, `on_navigation`) at
window creation, so it runs BEFORE ours. For `_blank` with
`OPEN_EXTERNAL_LINKS_IN_BROWSER = False` it calls `self.load_url(uri)` — that is
what navigated the main webview. Our later `decision.ignore()` was too late.
Also `window.events.loaded` fires per page (splash, then app) → double connect.

Fix (`desktop.py` `_install_new_window_handler`): `wv.disconnect_by_func(
browser.on_navigation)`, then connect ONE wrapper: our handler handles `_blank`
(→ `window.__su1raOpenInPane(url)` + `ignore()` + `return True`), everything else
is delegated to pywebview's original `on_navigation` (downloads/response
policy keep working). Guard flag `wv._su1ra_pane_nav` → installs once.

## 2. `[ summarize page ]` hidden on Bing results (badge `✗ js`) — FIXED
Bing result links are `bing.com/ck/a?...&u=a1<base64url>` redirect wrappers. The
pane stored the wrapper; the backend fetched a 65-char JS redirect stub →
`kind: js` → no summarize button. Fix: `unwrapRedirect()` in `App.jsx` decodes
`u=a1…` to the real URL, applied in `browserNavigate` and
`window.__su1raOpenInPane`. Verified 30/30 live Bing links decode to real sites.
Known limits: in-iframe navigation (clicking links INSIDE a page) is not tracked —
summarize uses the last pane-level URL; page text truncated at ~12k chars.

## 3. Summary request message was a huge wall of text — FIXED
`ChatView.jsx` `UserMsg`: messages matching the summarize header
(`PAGE_SUMMARY_RE`) render as `// summarize page: <title>` (URL in hover title).
Display-only — full text still stored + sent to the model; applies to old history
too. `[ edit ]` hidden for these; copy/redo kept.

## 4. Summarize failed on a fresh app start ("Unprocessable Content") — FIXED (pending user test)
Not model loading: app boots with no active chat, so the button posted
`conversation_id: null` and `PageSummarizeRequest.conversation_id: int` → 422.
Fix: `conversation_id: int | None = None` (backend never used it). The text then
goes through normal `send()`, which creates the chat and loads the model like any
message. Verified with TestClient: null id → 200, 12000 chars.

## 5. Pane divider drag got stuck / pane covered the whole app — FIXED (pending user test)
Likely cause: handle used `onMouseDown`, so `e.pointerId` was undefined and
`setPointerCapture` silently failed; the pane's iframe then swallowed
move/up events → stuck drag. Fix (`App.jsx` `startResize`, `index.css`):
`onPointerDown` (capture actually works), `body.pane-resizing` class during drag
(`pointer-events: none` on iframes + `.ide-pane`, `user-select: none`,
col-resize cursor), max width clamped to `innerWidth - 360` so the chat column
can't be swallowed. Clamp applies on drag only (a saved oversized `ide_width`
persists until the next drag).

---

# Su1ra work session — 2026-10-13 (rename: /code → /build)

## What
The mode formerly known as "code" is now **build** — `/build` (toggle) and
`/build <msg>` (one-shot). Reason: the mode covers decks, docs, sheets, SVGs and
apps, not just code. Word chosen: "build" (pairs with /casual, reads naturally
in one-shot use).

## Surfaces renamed (user-visible only)
- Command `/code` → `/build` in COMMANDS (`/help` + tab-complete picker)
- Header + `/modes`: mode display `code` → `build` (`· casual/build ·`)
- All system confirmation lines (build mode: on / casual exit / modes dump)
- Settings modal: "Loadout — /build switches between these", "Build model"
  (both sections), think + sysprompt + workspace-root notes → "build mode"
- Empty-chat hint (ChatView), onboarding step 3 (OllamaSetup), composer hint
- README.md modes section + command table + workspace happy path
- AGENTS.md naming note + section titles

## Deliberately NOT renamed (no DB/API migration)
- API field `code_mode` (ChatRequest), settings keys `loadout_code_model` /
  `loadout_code_ctx`, JS identifiers `codeArmed`/`codeMode`/`leaveCodeMode`/
  `codeModel`, backend comments
- `/code` still works as a HIDDEN alias (same App.jsx handler branch, not in
  COMMANDS) so muscle memory doesn't break; not tab-completed

## Verification
- `yarn build` clean (1.67s); bundle contains new strings, zero stale
  "/code <msg> / toggle code mode / use /code" strings
- backend ast.parse clean (main.py, workspace.py)
- Live UI click-through pending (user)

## Follow-up (same day): settings panel loadout headers
- `# code` loadout title → `# build`; "Code context" → "Build context"
  (both the split grid and the stacked narrow-view variant).
- Remaining "code" in the modal is legit: the sandbox toggle ("model-run code")
  and minified helper names — nothing user-facing left.
- `yarn build` clean (1.81s).

---

# Su1ra work session — 2026-10-13 (inline SVG artifact preview + download)

## Why
Asking for an SVG rendered a raw ```svg code block with only [ copy ]. User
wants a proper in-app displayer + a save button that drops the file in
~/Downloads like every other artifact.

## What
- **Inline SVG displayer (ChatView.jsx):** a code block is treated as an SVG
  artifact when fenced ```svg, or when a bare/xml block's root is <svg
  (`isSvgBlock`). It renders a 280px preview iframe ABOVE the code
  (`svgPreviewDoc`): checkerboard canvas (shows transparency), svg scaled to
  fit via CSS. `sandbox=""` — no scripts, no same-origin, no forms. Preview +
  [ download ] are suppressed while streaming (partial svg churn).
- **[ download ] in the svg code head** → existing artifact download path
  (`downloadArtifact(code, css, js, kind)` — kind threaded through).
- **Backend /api/download:** `DownloadBody.kind` ("html" default | "svg").
  svg branch writes `su1ra-<name>.svg` in ~/Downloads with the same -2/-3
  collision numbering; sanity-checks `<svg` in first 2000 chars (422); unknown
  kinds → 422. HTML/project path untouched.

## Security note
Model-generated SVG is untrusted input: preview runs in a fully sandboxed
iframe (scripts/forms/same-origin all blocked) — event handlers inside the svg
cannot touch the app. Download writes .svg only after the root check.

## Verification
- Backend live (scratch port 8765): svg → su1ra-artifact.svg, collision →
  -2.svg, filename → su1ra-moon.svg, non-svg → 422, bad kind → 422, html path
  unchanged. Test files cleaned from ~/Downloads (user's own su1ra-artifact-3.html kept).
- `isSvgBlock` unit-checked in node: 7/7 cases (svg fence, bare <svg, xml+svg,
  xml non-svg, python, html, plain).
- `yarn build` clean; main.py parse clean.
- NOT verified live in the UI: the preview iframe rendering + [ download ]
  click-through (user runs desktop.py).

---

# Su1ra work session — 2026-10-13 (build_pptx tool: AI decks)

## Why
Build mode had no first-class way to make presentations. Model-written
python-pptx is unreliable (EMU coordinate math, overflow bugs, ~no styling
consistency). Decision (with user): approach C — dedicated structured tool +
run_python as escape hatch; preview = own lightweight HTML slide player in the
existing artifact pane (no LibreOffice, no CDN — the sandboxed iframe has no
network anyway).

## What
- **backend/pptx_builder.py (new, ~450 lines):**
  - `build_deck(outline, project_dir)` — validates a JSON outline (max 60
    slides; title/section/bullets/two_col/table/image; optional speaker notes
    per slide; "> bullet" = accent emphasis line; image paths relative to the
    project, png/jpg/gif/bmp/tiff only) then writes `<stem>.pptx` AND
    `<stem>.preview.html` into the project dir. Bad outline → OutlineError,
    tool text tells the model exactly what to fix. Missing image → warning +
    styled placeholder, never a failed deck.
  - **No-drift trick:** one THEMES + one LAYOUT_IN dict feed both renderers;
    the player stage is 960x540 so preview px == slide pt (72px/in) — sizes
    match by construction. Themes: terminal-dark (Consolas) + clean-light
    (Calibri).
  - The pptx uses the blank layout + manual textboxes, 16:9, accent rules,
    slide numbers, speaker notes via notes_slide.
  - Player: vanilla JS, ←/→/space/pgup/pgdn/home/end, click zones, prev/next
    buttons, progress bar, DECK JSON injected with `</` escaped. Images
    embedded as data URLs (iframe has no file access).
- **backend/main.py:** build_pptx registered in TOOLS (gated by the existing
  strict code-mode tool gating), dispatch branch runs it IN-PROCESS (like ws_*
  tools — no sandbox, pure python, no network), tool event reports the player
  html as `path`, format_pptx_result for the chat line, unknown-tool list
  updated, code-mode directive now says "decks → build_pptx".
- **frontend/src/App.jsx:** artifact bridge also fires on build_pptx events →
  the player auto-opens in the preview pane.
- **Docs:** AGENTS.md tool notes, fplan.md parked item ticked.

## Revision loop
Calling build_pptx again with the same filename overwrites both files in
place — "make slide 3 punchier" is one cheap tool call, no pptx surgery.

## Verification
- Builder unit-tested live: 6-slide deck (all layouts) builds; re-opened with
  python-pptx → 6 slides, 13.333x7.5in, notes present; player 10KB self-
  contained; 4 bad-outline rejections give actionable messages; missing image
  → warning + placeholder; clean-light theme + same-filename regeneration OK.
- Player inline JS: node --check passes.
- `import main` clean with TOOLS = [run_python, ws_*, read_document,
  build_pptx]; formatter output sane; `yarn build` clean (1.85s).
- NOT verified live: actual rendering in the app's WebKitGTK pane (user runs
  desktop.py). Text wrapping in the player will differ slightly from
  PowerPoint's — structure/styling match by construction.

---

# Su1ra work session — 2026-10-13 (fix: build_pptx preview did not auto-open)

## Root cause
The tool-event serializer only attached `path` for ws_* tools:
  `"path": ws_path if name.startswith("ws_") else ""`
So build_pptx ran fine (files written) but the frontend artifact bridge never
received the player path → no auto-preview. The dispatch branch DID set
ws_path = preview; the serializer dropped it.

## Fix
backend/main.py: `"path": ws_path if (name.startswith("ws_") or name == "build_pptx") else ""`
(one line). Frontend bridge + workspace/read needed no changes.

## Verification (live, in-process)
Drove the real /api/chat generator with a stubbed ollama (matching its
normalized chunk protocol: {"tool_calls": [...]}, {"done": ...}):
  tool event name=build_pptx, path='chain-test.preview.html', exit=0,
  output "[pptx ok] chain-test.pptx · 1 slide(s) ..." then
  GET /api/workspace/read?path=chain-test.preview.html → 200, 7559 chars.
Chain build_pptx → event path → bridge → player is proven.
Test artifacts + test conversations cleaned from the user's DB/Projects dir.

## User action needed
Fully quit + relaunch the app so the backend picks up the fix (dist already
rebuilt earlier — no frontend change in this fix).

---

# Su1ra work session — 2026-10-13 (fix: build_pptx kept rejecting the model)

## Symptom (screenshot)
Model thinking: "the tool keeps rejecting it... rejecting my JSON format" →
gave up and wrote a plain HTML deck instead. Tool never produced a pptx.

## Root causes (two, both real)
1. **finalize_tool_call's run_python fallback poisons other tools:** when a
   model emits tool args as a MALFORMED JSON string, finalize does
   `args = {"code": args}` — so build_pptx received {"code": "..."} with no
   slides → reject → model blames its JSON → retry loop.
2. **Validator was written for perfect JSON:** unknown layout names ("bullet"
   vs "bullets", "cover"), unknown themes ("dark", "neon"), stringified
   slides arrays, single-object slides — all hard-rejected.

## Fixes
- **main.py dispatch:** build_pptx recovers the outline from a parked
  args["code"] string (json.loads) before building.
- **pptx_builder hardening (normalize, don't reject):**
  - accepts outline as a JSON string / under outline|deck|slide_deck|
    presentation keys (incl. whole-outline objects) / parked under "code"
  - slides: array | single object | JSON-encoded string; bullets/rows/columns
    accept alias keys (points, bullet_points, items, data, col1/2,
    left/right_bullets) and JSON strings
  - layout aliases (bullet/list/points/content/text→bullets, cover/
    title_slide→title, divider/heading/chapter→section, columns/comparison/
    split→two_col, picture/photo→image); unknown layout → INFER from present
    keys + warning, never reject
  - theme aliases (dark/terminal/mono, light/bright); unknown theme → warn +
    default instead of reject
  - missing filename → derived from the first slide title
  - only truly unrecoverable input still rejects, with a teaching message
    (straight quotes, no trailing commas)

## Verification
13/13 hostile battery (incl. both root causes + the original happy path with
pptx re-open validation). backend parse + import clean. Frontend untouched —
no rebuild needed; RESTART the app to load the new backend.

---

# Su1ra work session — 2026-10-13 (activity indicator: sine wave)

## Why
During tool loops the app looks frozen — tokens stop, no visual signal until
[ stop ] flips back to [ send ]. User asked for a tiny accent sine wave above
the composer while working, gone when idle again.

## What
- Composer.jsx: `SineWave` component (72x14 svg, accent-colored sine path)
  mounted only when the existing `streaming` prop is true. That prop already
  spans the WHOLE request — token streaming AND the tool loop (setStreaming
  wraps the fetch in App.jsx) — so the wave covers quiet tool stretches too.
  Unmounts the moment [ stop ] → [ send ] flips.
- index.css: `.sine-wave` + `.sine-path` — dash-offset marching animation
  (0.9s linear, dasharray 6/4) + 1.6s breathe fade (opacity 0.55→1). Pure CSS,
  no JS timers, zero layout shift (block above the box).

## Verification
yarn build clean; class names + keyframes present in dist assets. Live look:
needs the user's restart + a running generation.

## Docs sweep (same day, v0.3.1 wrap-up)
- THIRD-PARTY-NOTICES.md: added the six backend libs shipped by the installer
  but missing from the notice (pypdf, python-docx, python-pptx, openpyxl,
  beautifulsoup4, Pillow) — requirements.txt was ahead of the notices.
- fplan.md: GitHub-releases item re-targeted to v0.3.1 + note that the exe
  must be rebuilt on Windows (PIL un-excluded from su1ra.spec for build_pptx).
- README/AGENTS verified: zero stale "/code <msg>" or "code mode" user-facing
  refs; version strings all v0.3.1.
- report/AGENTS.md (snapshot copy inside report/): header bumped to v0.3.1 for
  consistency; the LIVE agent instructions are the root AGENTS.md (this one is
  an older snapshot kept for the report trail).

---

# Su1ra work session — 2026-10-13 (dev launchers)

## What
Two double-clickable dev launchers at the repo root (user request: open dir →
make venv → use venv → run desktop.py):
- **launcher-linux.sh** (bash): cd to script dir, create .venv if missing,
  source .venv/bin/activate, pip install backend/requirements.txt + pillow on
  first run (guarded by an import probe, not a flag file), build
  frontend/dist if missing (yarn||npm), run desktop.py. On crash: exit code +
  distro-specific GTK/QT binding hint if neither `gi` nor `qtpy` imports
  (arch/debian/fedora package names) — the exact cryptic failure a fresh
  machine hits with pywebview. `PYTHON` env var overrides the interpreter.
- **launcher-win.bat** (CRLF, DOS batch): same flow — python → `py -3`
  fallback (`PYTHON=` override), .venv\Scripts\activate.bat, requirements +
  pillow, frontend build via yarn||npm, desktop.py; pause-on-error so the
  window survives crashes.

## Notes
- pillow added explicitly: build_pptx needs it (0.3.1) but it is not in
  requirements.txt (it's a pptx_builder lazy import).
- Windows file saved with CRLF line endings (cmd.exe misbehaves with LF).
- Frontend build step is a safeguard: desktop.py serves frontend/dist.

## Verification
- Linux launcher end-to-end in a disposable copy (fresh venv): venv created,
  all deps installed, desktop.py launched (only failed at GTK bindings —
  absent in the headless test sandbox, present on real machines; launcher now
  prints the fix hint for exactly that case). bash -n clean.
- win.bat: CRLF verified (od), syntax review only (no Windows here).

---

# Su1ra work session — 2026-10-13 (build_xlsx / build_docx / build_pdf)

## What
The pptx pattern extended to the other school formats. New module
**backend/doc_builders.py** (~450 lines) with the SAME contract as
pptx_builder: model sends a JSON outline, backend owns layout, writes the
real file + a self-contained `<name>.preview.html` into the project dir, and
returns {ok, path, preview, sheets|blocks, warnings}. OutlineError messages
teach the model how to fix bad input. Same normalization hardening as the
pptx fix (JSON-stringified payloads, alt keys incl. "content", parked
args["code"] recovery, alias keys, "a bare string becomes a paragraph").

- **build_xlsx** (openpyxl): sheets=[{name, rows}]; first row = styled frozen
  header (accent fill), numeric cells stay numeric, column widths auto-sized,
  31-char Excel sheet-name cap honored. Preview: sticky sheet tabs + grid.
- **build_docx** (python-docx): flat blocks list — h1/h2/p/bullets/numbers/
  table(first row=header, "Light Grid Accent 1" style)/pagebreak; title
  centered with accent rule. Preview: A4 white pages, same structure.
- **build_pdf** (reportlab, NEW dep requirements.txt reportlab==5.0.1): same
  block list; A4 platypus doc, striped tables, real PageBreak. Preview: same
  page rendering as docx.

## Wiring (main.py)
- 3 tools in TOOLS (strict code-mode gating as usual), dispatch branch runs
  them in-process with args["code"] recovery, format_doc_result for chat
  lines, directive now lists all four build_* formats.
- Tool-event serializer: `name.startswith("build_")` (future-proofs build_*).
- su1ra.spec: hiddenimports for the lazy imports (documents, pptx_builder,
  doc_builders, pypdf, docx, pptx, openpyxl, bs4, PIL, reportlab) — cheap
  insurance for the installer.
- Launchers: import probe extended (docx/openpyxl/reportlab).
- THIRD-PARTY-NOTICES: ReportLab added (Pillow + the doc libs were already
  added earlier today).

## Verification
- 15/15 unit battery (xlsx numeric cells + reopen, docx reopen w/ table text,
  pdf reopen: pagebreak → 2 pages, text extraction present; aliases,
  stringified payloads, unwraps, empty-input rejections, previews offline).
- E2E through the real chat generator (stubbed model): all three tools ran in
  the tool loop, events carried preview paths, files exist in the project dir,
  chat lines formatted. Test files + conversations cleaned.
- main.py parse + import clean; TOOLS = 11; yarn build clean.
- NOT verified live: rendering in the pane (user restart needed).

---

# Su1ra work session — 2026-10-13 (AI always starts projects in a NEW folder)

## Why
The model could dump files straight into the workspace root (or reuse whatever
project was active). User rule: the AI must ALWAYS make a new directory before
beginning a project, never write into the current directory.

## What
- **NEW tool `ws_cd`** (the model previously could not switch projects at all
  — it had to ask the user to run /mkdir + /cd). Dispatch does mkdir-if-missing
  + set_active_project atomically, so "start a project" is ONE tool call:
  ws_cd photosynthesis-deck → creates the folder if missing, switches to it,
  announces `[project: photosynthesis-deck — created]`. Existing project →
  switches with no "created". Escape attempts (../) and empty args → denied
  with the standard boundary errors. Accepts `project` or `path` arg.
- **Directive (code-mode sysprompt)**: NEW PROJECTS rule — always ws_cd a
  fresh kebab-case folder before producing files; NEVER write into the
  workspace root or reuse the current project for a different task; work in an
  existing project only when the user clearly means it ("fix my deck").
- **No-project hint** flipped: instead of telling the user to run /mkdir+/cd,
  it now tells the model to ws_cd itself.
- **Frontend**: on a successful ws_cd tool event, header project label syncs
  immediately (api.getSettings → setWorkspace) instead of going stale.
- Unknown-tool list updated; auto-context + /cd + /mkdir behavior unchanged.

## Verification
- Live dispatch tests: create+switch ("— created"), re-cd (no created),
  ../ escape denied (exit 1), empty arg denied, `path` alias accepted.
- Active project restored + test folder/conversations cleaned afterwards.
- parse + import clean; TOOLS = 12 (ws_cd added); yarn build clean.
- Restart needed (backend + frontend changed).

---

# Su1ra work session — 2026-10-13 (previews for pre-existing files: /preview)

## Why
Every build_* tool already writes <name>.preview.html (that shipped with each
tool). What was missing: previews for files NOT born from build_* — decks made
via run_python, PDFs/xlsx dropped into the project by hand.

## What
- **doc_builders.preview_existing(path)**: reads a real pptx/xlsx/docx/pdf/svg
  and renders the SAME style of <name>.preview.html next to it (pptx → slide
  headings + bullets via python-pptx text frames; xlsx → tabbed grid via
  openpyxl read_only; docx → pages via python-docx style mapping; pdf →
  per-page text via pypdf, first 60 pages; svg → checkerboard viewer).
  Normalized blocks (kind/text/items) — first draft emitted raw alias keys and
  KeyError'd in _docx_body; fixed. Unsupported ext / fake svg → OutlineError.
- **POST /api/preview {path}**: workspace.resolve boundary check (../ →
  denied), 404 on missing, 422 on unsupported.
- **/preview <file> console command** (+COMMANDS list, /help, tab-complete):
  calls the endpoint, prints `// preview: <name>.preview.html (from <src>)`,
  opens it in the artifact pane via the existing refreshFilePreview.
- api.js: previewFile().

## Verification
- 8/8 unit battery: raw pptx (title text lands in the preview), builder-made
  xlsx/docx/pdf, svg, .txt rejected, fake svg rejected, previews offline
  (no src/href remote refs — xmlns identifiers not counted).
- Endpoint live via ASGI: 200 + file written; ../ escape and missing → 422/404.
- parse + import clean; yarn build clean. Restart needed.

---

# Su1ra work session — 2026-10-15 (fix: ws_ls/ws_read/ws_write/ws_edit silently killed the stream)

## Symptom
Build mode, capable model: it calls ws_ls, the app shows "// running tool: ws_ls ...",
then the stream just ENDS — sine wave stops, [stop] flips back to [send], no error
shown anywhere. Same with ws_edit (and presumably ws_read/ws_write).

## Root cause (reproduced in-process on Windows, not guessed)
`backend/main.py` tool dispatch, ws_* branch: the `ws_ls`/`ws_read`/`ws_write`/
`ws_edit` paths assigned only `ws_res` — `result`/`result_text` were assigned ONLY
in the `ws_cd` sub-branch and the `else` (ws_mkdir) sub-branch. First tool call of
the request hits `store.add_message(..., result_text)` with `result_text` UNBOUND →
`UnboundLocalError` → the chat generator dies right after `tool_start` was yielded →
the NDJSON response closes with no error event → frontend reader sees EOF →
`onDone()` → streaming false. Silent stop, exactly as reported. (`build_*`,
`run_python`, `read_document` set both vars, which is why decks/sheets kept working.)
Regression came in with the ws_cd commit (2026-10-13): the shared
`result_text = format_ws_result(ws_res)` got scoped into the mkdir/ws_cd paths only.
The earlier E2E verified build_* + ws_cd but never ws_ls/read/write/edit through the
chat path — that's the test gap.

## Fixes (backend/main.py only; no frontend change, no rebuild of dist)
1. Generic `result`/`result_text` assignment now applies to every ws_* tool except
   ws_cd (which sets its own "[project: ...]" text): `if name != "ws_cd":`.
2. Defaults-before-dispatch: `result`/`result_text` are initialized BEFORE the
   dispatch chain ("[internal error: tool 'X' produced no result...]"). No branch
   can leave them unbound (this bug class now degrades to a visible tool error the
   model can react to, and the loop continues), and a second tool call can never
   reuse the previous call's stale result text.

## Verification
- New repro `report/report/repro-tool-loop.py` (APPDATA redirected to a temp dir —
  user's real DB/workspace untouched): drives the REAL /api/chat generator with a
  scripted two-round ollama stub across 10 cases — ws_ls (with and without args),
  ws_read, ws_edit, ws_write, ws_mkdir, ws_cd, build_pptx, read_document, unknown
  tool. ALL 10 complete the loop (tool_start + tool event + done). Before the fix,
  ws_ls died with UnboundLocalError (traceback captured).
- `ast.parse` clean; test temp dirs cleaned from %TEMP%.

## User action needed
Restart the app so the backend picks up the fix (no frontend rebuild needed).
NOTE: the freshly built Su1ra-setup-x64.exe PREDATES this fix — rebuild the
installer if the fixed build should ship.

---

# Su1ra work session — 2026-10-15 (per-mode system prompts + per-chat mode persistence)

## Ask
1. Rebuilt sysp.txt needs to re-seed — verified it happens automatically on next
   boot (stored default was pristine == marker; new 10932-char text pushes).
2. sysp.txt showed in BOTH modes' settings boxes — casual must not show/carry it;
   each mode gets its own system prompt (casual ships EMPTY by user's choice).
3. /chats: one mixed list — want BUILD and CASUAL split (left/right columns).
4. Opening an old build chat from casual must switch the mode automatically.

## Root causes
- PROMPT LEAK: frontend STAMPED the global default (sysp.txt) into every new
  conversation's per-chat system_prompt at creation (chatDefaultsRef spread),
  and SettingsModal displays per-chat-else-default -> sysp visible in casual.
  Backend only ever SENT it in build, so it was display + stored-data leak.
- NO MODE PERSISTENCE: conversations had no mode column at all — mode was
  per-request (body.code_mode) + transient frontend state, so reopening a chat
  could not restore what it was.

## Implementation
Backend:
- store.py: conversations.code_mode column (ALTER migration), _conversation_dict
  exposes it, create/update accept it. One-time normalization (guard setting
  perchat_sysp_norm): clears per-chat system_prompt stamps that are byte-equal
  to a bundled default (old marker or new text) — customs survive; backfills
  code_mode=1 for chats that produced tool messages (only build chats did).
- main.py: ConversationCreate/Update + endpoints accept code_mode;
  default_system_prompt_casual setting (GET/PATCH); chat() resolves
  per-chat override -> else mode default (build=sysp.txt, casual=casual default).
  Build still appends the tool directive + project context after it.
Frontend (App.jsx):
- createConversation calls (newChat, send lazy-create, attachment lazy-create):
  no system_prompt stamp; pass code_mode (chat tagged with birth mode).
- selectConversation: MODE FOLLOWS THE CHAT — flips codeArmed + picker model +
  new-chat ctx defaults to the target loadout (deliberately lighter than
  /build: no settings rewrite, no forced IDE open), background eviction.
- Manual /build // /casual with a chat open: retagActiveChat patches its mode.
- /chats: two monospace columns (BUILD left, CASUAL right), global ordinals
  kept so /chats <n|id> resolution is unchanged; 20-row cap with overflow note.
- /modes: sysprompt label reflects real resolution (per-chat / sysp.txt /
  casual default / off).
- saveSettings: systemPromptScope ('default'|'chat') — default edits write
  default_system_prompt (build) or default_system_prompt_casual (casual) only;
  per-chat edits patch the open chat only. No cross-stamping ever again.
- SettingsModal: mode prop + defaultSystemPromptCasual prop; shows per-chat
  override else the MODE's default; reset = bundled sysp (build) / empty
  (casual); scoped autosave payload.
- frontend rebuilt (yarn build) — served by backend on :8000.

## Verification
- report/report/repro-mode-prompts.py — 19 checks, ALL PASS (isolated APPDATA):
  casual default ships empty; build default = sysp.txt; normalization clears
  stamps + keeps customs + backfills tool-msg chats; code_mode persists through
  create/update; prompt resolution matrix (build/casual x default/override/none,
  no cross-leak); API models accept the fields.
- report/report/repro-tool-loop.py — 10/10 tool cases still pass after changes.

## User action needed
Restart the app (backend + rebuilt UI). Normalization runs once on boot: old
chats whose per-chat prompt == a bundled default are cleared; chats with tool
history retag as build. Installer predates all of today's fixes — rebuild
before shipping.

## Follow-up same day — /build and /casual now open a NEW chat in the target mode
User: switching modes stayed in the same chat, which fights the per-chat mode
model (and retagging on switch was the wrong move). New semantics:
- Mode switch (via /build toggle, /build toggle-off, /casual) = a FRESH chat on
  the new desk. The chat being left is untouched — it keeps its mode + history
  and stays in its /chats column.
- Empty current chat (no messages yet) is RETAGGED + REUSED instead of creating
  another empty shell (startModeChat) — toggling back and forth can't spam /chats.
- selectConversation still follows the chat's mode (unchanged).
- retagActiveChat removed (was dead the moment switches stopped retagging);
  applyModelCtx no longer patches the active conversation (picker + new-chat
  defaults only).
- One-shot /build <msg> unchanged (arms for one message in the current chat).
Frontend rebuilt; repro suites re-run: 19/19 mode-prompt checks + 10/10 tool
loop cases pass.

## Follow-up same day — /ide → /editor, general-purpose file-type editor
- Renamed across user surfaces: /editor command (/ide kept as hidden alias,
  /code precedent), pane title "editor", COMMANDS list, attachEditorRun label
  ("// attached: editor run — <file> (exit n)", ext-matched code fence),
  sendEditorToChat wording. Component file IdePane.jsx → EditorPane.jsx;
  state ide* → editor*. Settings keys STAY ide_open/ide_width (DB compat,
  code_mode precedent). CSS: new .ide-filename header input.
- Generalized from python-only to file-type-aware: the buffer belongs to a
  filename (editable header field, default scratch.py). Run saves the buffer
  to <DATA_DIR>/scratch/<filename> and executes THE FILE by extension —
  .py (frozen-aware python_exe(): sys.executable in the bundled exe is
  su1ra.exe, NOT python — latent bug fixed), .js/.mjs/.cjs (node), .sh/.bash,
  .ps1, .bat/.cmd, .rb, .pl, .lua. Missing interpreter or non-runnable ext
  (md/txt/json = save-only) → clean 422; frontend disables run + status hint.
  Filename sanitized (_FILENAME_RE, basename, traversal rejected).
- New POST /api/editor/file (save without run). PtySession generalized to
  (argv, cwd, env); legacy Windows path spawns argv (30s cap kept).
- Verification: report/report/repro-editor.py 11/11 PASS (py runs from file +
  __file__ semantics, node, cmd bat, md 422, traversal/subdir rejected, ruby
  missing-interp 422, save endpoint + validation); mode-prompt suite 19/19 +
  tool-loop 10/10 still green. Frontend rebuilt.

## Follow-up — html/svg in the editor: run = preview (user asked why "save only")
page.html showed "not runnable — save only": RUNNABLE only listed terminal
interpreters. Added PREVIEWABLE (html/htm/svg): run button enabled, labeled
"preview", saves + hands the buffer to the artifact pane (onPreview ->
setArtifact + preview tab, path null = buffer-backed). True non-runnable types
(md/txt/json) keep the save-only state. Frontend rebuilt.

## Follow-up — system monitor (btop-lite) in the composer foot, bottom-left
- Backend: /api/sysmon + SYSMON sampler task (started from the startup event,
  2s cadence, pure stdlib — NO psutil, frozen build unchanged). cpu =
  GetSystemTimes delta (Win) / /proc/stat delta (Linux, needs one tick);
  ram = GlobalMemoryStatusEx dwMemoryLoad (Win) / MemTotal-MemAvailable
  (/proc/meminfo); disk = shutil.disk_usage(DATA_DIR) — NOTE shutil has NO
  .percent (that's psutil) — computed used/total; gpu = nvidia-smi
  utilization (+ vram fill) discovered once in a worker thread, null when
  absent (Intel/AMD iGPU boxes get a dimmed empty bar, tooltip 'unavailable').
  Verified live on this machine: cpu 28.1 / ram 54 / disk 87 / gpu null.
- Frontend: SysMonitor.jsx polls every 2s; 2x2 grid of thin bars, each between
  literal [ ] brackets, colored fills (G gpu = --accent, M ram = --sm-green,
  D disk = --sm-amber, C cpu = --sm-blue), NO numbers on screen — real values
  in the hover tooltip only. Positioned fixed bottom-left (24px/14px); hidden
  under 1180px window width so it never collides with the centered composer.
  Rendered in Composer's new .composer-foot row (sysmon left, hint right).
- frontend rebuilt; endpoint smoke-tested via TestClient (200 + live values).

## Fix — sysmon "bars do nothing" (user report)
Diagnosis from screenshot: brackets rendered (new frontend live) but all fills
empty -> the RUNNING backend pre-dated /api/sysmon (netstat showed :8000
TIME_WAIT, no listener at check time; app closed). Frontend polls were 404ing
-> stats stayed null. Fix = full app restart. Also fixed a real bug found
while diagnosing: the sampler task was fire-and-forget create_task (no held
reference — asyncio may GC it); now start_sysmon() holds _sysmon_task.
SysMonitor now distinguishes offline (3 consecutive failed polls -> cluster
dimmed, container tooltip 'restart the app') from per-bar unavailable.
Rebuilt frontend; boot-path test (reset_session_settings -> sampler live ->
endpoint 200 with cpu/ram/disk) passes.

## Follow-up — editor v2: .scratch root + explorer + dirty/ctrl+s + CodeMirror
- Scratch root moved to ~/Documents/.scratch (user-visible, dot-prefixed app
  folder). One-time migration: legacy %APPDATA%/su1ra/scratch files COPIED
  (not moved) into the new root on first editor_root() call (process-level
  flag; skipped when root exists).
- Subfolders now first-class: _editor_rel_path validates slash paths
  ('proj/main.py', per-segment regex, ../ and . rejected, resolved-inside-root
  check), /api/run cwd = the file's PARENT dir (sibling imports work in
  projects), save creates parent dirs. rel from /api/editor/open is
  as_posix()-normalized (Windows backslashes confused the frontend test).
- New endpoints: GET /api/editor/open?path= (read into buffer, 400k cap,
  404/422 clean), GET /api/editor/tree (recursive tree, depth 5, 800 entries,
  dirs-before-files), POST /api/editor/mkdir (folders OR empty files).
- Frontend EditorPane: CodeMirror 6 (basicSetup + per-ext langs py/js/html/
  css/json/md; theme Compartment follows data-mode light/dark, transparent
  bg, mono; Mod-s keymap), external code changes dispatched into CM, custom
  gutter dropped (CM line numbers). Explorer sidebar (files toggle): tree,
  click file = open (loads content + snapshot), [+file]/[+dir] with
  collision-avoiding names. Dirty = code !== snapshot: '· unsaved' next to
  filename + in status line; ctrl+s saves (window listener + CM keymap);
  save refreshes tree. run() reads codeRef (no stale prop).
- Verification: repro-editor2.py 12/12 (migration, subpath save/open/mkdir,
  tree nesting, run-with-sibling-import + cwd, traversal still blocked);
  repro-editor.py updated for new root (11/11); mode-prompts 19/19 +
  tool-loop 10/10 green. Frontend built with CM bundles.

## Follow-up — btop-flavored editor pane + movable bottom section
- Bottom output/terminal wrapped in .ide-bottom (fixed px height, default 240):
  tinted top border (color-mix accent 38% + border), four box-drawing corner
  glyphs (┌┐└┘, absolutely positioned ON the line, panel bg masks under,
  pointer-events none), and an .ide-split drag row (label "output" punched
  into the border line + centered ··· grip; pointer capture pattern per
  AGENTS.md — onPointerDown/Move/Up/Cancel, body.pane-resizing reused to mute
  iframes). Drag up = taller; clamp [90, paneHeight-280]; xterm refits via
  existing ResizeObserver + fit effect deps now include termH.
- Pane outer border tinted accent (22% mix, right edge flush); status bar is
  an inverted-ish strip: accent 9% bg + btop-line top border + brighter text.
- build clean. (Visual: verified only structurally — user confirms on screen.)

## Follow-up — full btop panel system + accent-derived hue family
- Every section of the editor pane is now its own btop-style bordered box,
  not just the output: `.panel` class (border, relative, column flex) with
  hue modifiers `.h-a/b/c/d` that set `--ph` (panel hue); `--ph-line` is
  `color-mix(--ph 38%, border)`. Three panels in `.ide-body` + bottom:
  scratch explorer = h-b, code editor = h-a, output = h-c. Each gets a
  punched `.panel-title` (absolute, top -7px, panel bg masks the border
  line under it) and a shared `Corners()` component — ┌┐└┘ absolutely
  positioned ON the corners, panel bg padding masks the line beneath,
  pointer-events none. Title + borders + corner glyphs all take `--ph`,
  so recoloring is one custom prop per panel.
- Splitter visually merged into the top border: `.split-label` ("output")
  punched into the line like a panel title, `···` grip centered, hover
  brightens both toward --ph.
- Hue family (theme.js): `deriveHueFamily(hex)` derives an ANALOGOUS
  4-color set from any accent — --h-a IS the accent, --h-b rotates +45°,
  --h-c −50°, --h-d +105°, with saturation damped (×0.8/0.75/0.6, cap
  0.85) and lightness pulled into a readable band (0.2–0.72). HSL rotation
  implemented from scratch (hex→hsl→hex, ~15 lines) — no color lib.
  `applyAccent()` now sets all four vars, so every accent pick re-tints
  the whole panel system in-family (crimson → raspberry/teal, amber →
  gold/green). Duplicate applyAccent removed.
- Consumers: SysMonitor meters switched from hardcoded `--sm-green/amber/
  blue` to `--h-b/c/d` (G = accent, M = h-b, D = h-c, C = h-d), cell color
  passed as inline `--sm-c`; ide-status bar bg = `--h-a` 8% mix; pane
  outer border keeps its accent tint.
- CSS gotcha: `body.pane-resizing .ide-pane { pointer-events: none }`
  (pane-drag mute) also killed splitter drag INSIDE the pane — override
  added: `body.pane-resizing .ide-split { pointer-events: auto }`.
- Frontend built clean. Visual check still pending user restart (structure
  verified in code only).

## Installer rebuilt (2026-10-15 late)
- Full chain: `yarn build` (frontend) → `.venv/Scripts/python.exe -m
  PyInstaller packaging/su1ra.spec --noconfirm --distpath packaging/dist
  --workpath packaging/build` (~51s) → Inno Setup
  `"$LOCALAPPDATA/Programs/Inno Setup 6/ISCC.exe" packaging/su1ra.iss`
  (12.4s) → `packaging/output/Su1ra-setup-x64.exe` (30.3 MB, 22:13 — was
  19.2 MB at v0.3.0; growth = CodeMirror 6 + document-import deps).
- Bundle verified structurally: Analysis-00.toc contains main/store/
  gpumon (gpumon.py picked up from backend/), sysp.txt + frontend/dist
  datas embedded; ISCC "Successful compile". NOT verified end-to-end
  (no silent install/launch test was run).
- SHA256: 1F2A041EB96CDBCA7A8E3DE945E105397D2822DA0EBAC6033BC9930982859411

## Version → 0.3.2 + installer rebuilt with new metadata
- Bumped in all five spots: README title, AGENTS.md header, frontend/package.json,
  header brand-ver in App.jsx (UI shows the version — frontend rebuilt for it),
  su1ra.iss AppVersion. Full chain re-run (yarn → PyInstaller → ISCC, 12.9s).
- Exe metadata: ProductVersion 0.3.2. New SHA256:
  96E01BF03DD4AEDC38AA468B3204E560B1870CEFCDA9873B202A281C59350F1F
  (supersedes the 22:13 build hashed above — that one still said 0.3.1).
- report/AGENTS.md mirror re-synced after the version edits.
- WSL sandbox clarification for the record: the v0.3.1 commit message says
  "sandbox for windows via WSL" but NO WSL code exists in the repo (grep clean
  2026-10-15) — that item is the PARKED task report/report/wsl-sandbox-done.md.
  Windows tool runs today are UNSANDBOXED (bwrap is Linux-only) with only
  runner caps + the loud "sandbox: unavailable" label. Don't repeat the claim
  in release notes.

## WSL sandbox plan expanded in fplan (still unapproved/queued — user: "will add later")
- fplan.md "v2 ideas" one-liner → full plan block: option sweep of record
  (AppContainer reads user files; Windows Sandbox Pro-only + API-less; Hyper-V
  heavier; Job Objects ≠ isolation; Sandboxie driver burden; Docker = WSL
  underneath → WSL2 + bwrap wins), sandbox_backend setting, copy-into-distro-fs
  shape, probe chain, UTF-16 gotcha, scope guard (editor run button stays
  unsandboxed), acceptance summary, machine status. wsl-sandbox-done.md got a
  2026-10-15 probe update (WSL2+Arch present; python3/bwrap not installed yet).

## BUGFIX 2026-10-15 (Windows box): run_python relaunched Su1ra — second app window
- Report: user asked a model to build a script in /build mode; every `run_python`
  call popped a SECOND Su1ra window. The screenshot's "tool output · 10 lines"
  WAS that child's own boot log ([su1ra] window icon set → backend ready → ollama
  ready), then `// timeout — killed after 30s` — a GUI child writes nothing to the
  pipe, so the 30s cap killed it.
- Root cause: `runner.run_python` spawned `sys.executable`. In the PyInstaller
  build (`packaging/su1ra.spec` console=False) that is `su1ra.exe`; the bundle
  ships `python314.dll` but NO python.exe (verified: none under
  packaging/dist/Su1ra). main.py's EDITOR path had already been made
  frozen-aware (commit-era `python_exe()`) — the tool path never got the fix, so
  from-source runs looked fine and only the installed exe misbehaved.
- Fix (backend/runner.py):
  - `python_exe()` now lives in runner and is frozen-aware; honours
    `$SU1RA_PYTHON`, skips candidates named like our own exe (`is_app_exe`) and
    the zero-byte Store alias in `%LOCALAPPDATA%\Microsoft\WindowsApps\`
    (`is_store_alias` — spawning that opens the Microsoft Store). `interpreter_root()`
    follows the SAME interpreter (bwrap ro-bind target was pointing at the app dir).
  - No interpreter found → clean tool result (`error: "no_python"`, install Python
    or set SU1RA_PYTHON) instead of spawning a mystery exe.
  - `child_spawn_kwargs()` → `CREATE_NO_WINDOW` on nt only (passing a non-zero
    creationflags on POSIX raises in subprocess) so console children never flash:
    applied to run_python, /api/run legacy path, `ollama._run_capture` (the
    nvidia-smi/powershell probes ran every sysmon-ish call).
  - main.py `python_exe()` = thin alias to runner's, so the two paths can't drift.
- Verified (this box, source run): compile clean for runner/main/ollama/sandbox/
  gpumon; `run_python('import sys; print(sys.executable)')` → exit 0, real
  .venv python, no window; frozen-simulation (sys.frozen + APP_EXE_NAME=su1ra.exe)
  → picks .venv/PyManager python, exit 0; frozen + Store-alias-only PATH →
  None → `no_python` branch (Store never launched); uvicorn :8123 boot + live
  `POST /api/run` → correct interpreter, exit 0.
- NOT verified: the actual `packaging/dist/Su1ra/su1ra.exe` (needs an Inno
  rebuild — `packaging/build-windows.bat`; the fix is proven under a simulated
  frozen env, not the real exe). Rebuild before shipping.
- Still open (out of scope, deliberately): `desktop.py` has no single-instance
  guard, so any accidental relaunch = two windows + a second :8000 backend. The
  fix removes the trigger; the belt-and-braces lock is a separate decision.
- Unrelated to the parked WSL sandbox task (`wsl-sandbox-done.md`): that is about
  CONTAINMENT of tool runs on Windows; this was about which interpreter runs them.
  Windows tool runs are still unsandboxed + loudly labelled.

## CLOSE-OUT 2026-10-16 (early): the "10-minute hang / files went missing" investigation
- Method: read chat 55 straight from %APPDATA%\su1ra\app.db (messages + stats +
  tool_calls columns). Timeline: 430 ws_mkdir zeta-transform ([folder created])
  → ws_mkdir is ROOT-RELATIVE and does NOT switch projects (workspace.py:168),
  global active_project stayed "cheat" → 434/436 ws_write landed in
  cheat\index.html (7684 B @01:55) + cheat\zeta_transform.py (3385 B @01:58),
  tool results literally read [cheat\...] — model did not react to that.
  zeta-transform\ still EMPTY.

 - 432/438 turns: unclosed <antml:thinking> block, stats column NULL → stream never
  reached the done event, tool_calls NULL → content-fallback parser ignored it
  (only fires when a candidate block STARTS with "{", main.py). The user-visible
  "sat at a loading animation forever" (msg 432 alone ran ~10 min wall-clock)
  was NOT the app hanging — the model was emitting a long rambling thought then
  silently ended the turn ("Now I'll create a clean, well-designed webpage...").
- DECISION (user, 2026-10-16): user re-ran the same sysprompt + same model and
  the model behaved identically → judged a MODEL-side failure (ABQwen3.8-
  4b:latest struggling at 12288 ctx), NOT a software-integrity bug. Therefore
  do NOT add guardrails 1-3 (ws_mkdir autoswitch, done_reason-truncation
  surfacing, promise-without-tool tripwire). They were proposed and
  consciously DECLINED — do not re-propose them next session unless the user
  reopens it. Note on ctx: ~9.6k tokens used of 12288 by msg 438 → raising the
  build-loadout ctx slider (not the code) is the lever for small models.
- Files left in place on purpose: cheat\index.html + cheat\zeta_transform.py
  stay, zeta-transform\ stays empty — user may want them; do not clean up.
- Relevance to the run_python fix: model never reached run_python, so that path
  still only has simulated-frozen verification. The Inno rebuild + real
  build/exe test remains the pending proof.

## IMPLEMENTED 2026-10-16: WSL sandbox backend for Windows run_python
- Follow-up to the handoff (report/report/wsl-sandbox-handoff.md): the code
  plan is now written, wired, and verified on the Windows box (WSL archlinux +
  bwrap + python3 prepared in the handoff session).
- `backend/sandbox.py`: `win_to_wsl()` (drive path → /mnt/c/... direct, no
  wslpath spawn), `_run_wsl()` (UTF-16-safe decode, CREATE_NO_WINDOW
  via runner.child_spawn_kwargs, deferred import to break the runner↔sandbox
  cycle), `wsl_probe()` (cached: 10 min ok / 60s fail; `wsl -l -q` → first
  distro → `command -v bwrap; command -v python3` — never `which`, absent on
  Arch; missing-package reason carries the exact one-time
  `pacman -Syu --needed --noconfirm python bubblewrap` command, the stale-db
  gotcha from the plan), `wsl_wrap(workdir)` (bwrap argv exactly as proven:
  --unshare-all, uid/gid 65534, /usr ro + symlinks, /dev /proc tmpfs /tmp,
  workdir → /work rw via drvfs, --clearenv, PATH /usr/bin, inner
  `/usr/bin/timeout -s KILL 30 python3 -I -u -`).
- `backend/runner.py`: `run_python(code, sandboxed, cwd, backend="auto")`.
  Windows + auto|wsl → probe in a thread → wsl: code piped to python3 stdin
  (NEVER argv), mode="wsl", outer wait_for TIMEOUT+15 so the distro cold start
  isn't billed to the model; inner timeout maps exit 124/137 → timed_out. Probe
  fail → unsandboxed fallback, mode="unavailable" + probe reason. backend off /
  sandboxed False → mode off. Linux path untouched (regression).
- `backend/main.py`: `sandbox_backend` setting (auto|wsl|off, validated) in
  GET/PATCH; run_python dispatch passes backend; tool_result_text prints the
  probe reason (with install command) instead of a generic bwrap hint; boot
  warm probe `start_wsl_warm_probe()` (nt only, skips when off — best-effort
  task like sysmon).
- Frontend: SettingsModal gets «Sandbox backend (Windows): auto/wsl/off»
  select (commitNow path, disabled when the toggle is off) next to the sandbox
  toggle whose label no longer says "Linux only"; `.modal label.sandbox-row
  select` CSS override (the .modal input/select width:100% gotcha again).
  App.jsx boots sandboxBackend from settings, PATCHes it, passes it down.
- VERIFIED (real runs on this box, not simulated): harness with the venv
  python — 14/14: probe ok (archlinux), mode wsl, exit 0, print works,
  cwd /work, uid 65534, root = bin/dev/lib/lib64/proc/sbin/tmp/usr/work
  (no /mnt, no /etc), seed file read through the rw bind, out.txt written by
  the script visible on Windows, net blocked (Errno 101), sys.exit(3) → exit 3,
  `while True: pass` killed at 30.1s by the INNER timeout → timed_out + the
  "killed after 30s" line. Failpaths 7/7 (probe-absent → unavailable + reason,
  backend off / sandboxed False → off, real probe restores wsl). Live server on
  :8124: clean boots with the warm probe firing, settings round-trip
  auto→wsl→422(bogus)→off→auto, PATCH validation. Frontend rebuilt (vite build
  3.85s, pre-existing bundle-size warning only).
- E2E VERIFIED 2026-10-16 (after qwen3.5:0.8b pull): full in-app loop through
  the served UI (backend :8000 + bundled ollama, clicked in a browser):
  /build → new chat #57 (model qwen3.5:0.8b, loadout patched to it) → prompt
  asking for an exact run_python script → model's tool call routed through
  wsl_wrap → tool block rendered: `▸ tool: run_python · 11 lines` / 6 output
  lines — uid 65534, cwd /work, has_mnt False, root ['bin','dev','lib',
  'lib64','proc','sbin','tmp','usr','work'], net blocked [Errno 101] · [exit 0] —
  assistant summary followed. Write-back check: e2e_marker.txt created by the
  script inside bwrap landed at ~/Documents/su1ra_projects/cheat/ (the active
  project = run cwd), marker cleaned after. This closes the prior "NOT verified"
  gap; the only unproven surface left is the frozen exe + a Linux regression
  run.
- Two bugs caught by the harness while implementing: wsl_probe never committed
  its result to _wsl_state (wsl_wrap always saw ok=False → silent unsandboxed
  fallback); win_to_wsl dropped the slash after the drive letter
  (/mnt/cUsers/…). Both fixed + re-verified green.
- NOT verified: the in-app chat tool-block end-to-end (a build-mode message
  where the model calls run_python and the tool block shows sandbox: wsl) —
  ollama starts but this box has no model manifests (blobs orphaned, dirs
  empty), so it needs a hub pull first. The dispatch line is one settings-read
  away from the harness path, but claim nothing until it's clicked through.
  Also unproven: real frozen exe (still needs the Inno rebuild), Linux
  regression run (no Linux box in this session), workdir path with SPACES
  through wsl.exe argv reconstruction (documented limitation).
- Machine state at end of session: temp harness files in
  %TEMP%/su1ra_wsl_harness.py + su1ra_wsl_failpaths.py (rerun anytime —
  nothing in the repo depends on them). app.db sandbox_backend left at default
  auto. git tree has the same uncommitted working-tree changes as before plus
  sandbox/runner/main/App/SettingsModal/index.css edits and doc updates.

## IMPLEMENTED 2026-10-16 (Windows): link-clicks-replace-app fix extended to EdgeChromium
- User reported `/web` still replaces the whole app — on the WINDOWS boot (the
  original 2026-10-13 fix was done on the Linux/GTK boot). Confirmed by code:
  `_install_new_window_handler()` requires `import gi` (WebKitGTK) — it never
  runs on Windows (`ModuleNotFoundError`), so Windows only had
  `OPEN_EXTERNAL_LINKS_IN_BROWSER=False`. pywebview 6.2.1 on Windows uses the
  winforms/EdgeChromium backend.
- Root cause (pywebview `edgechromium.py:on_new_window_request`): with the
  setting off it does `self.load_url(uri)` and `load_url` sets
  `WebView2.Source` → the TOP-LEVEL webview navigates → whole app replaced. So
  the "persists on Windows" was NOT the GTK fix regressing — the fix never
  existed for Windows.
- Desktop.py got `_install_new_window_handler_win()`; the dispatcher
  `_install_new_window_handler()` now routes `os.name == 'nt'` to it and keeps
  the GTK path otherwise. Working tree had desktop.py UNCHANGED since v0.3.2, and
  the GTK fix is present/intact in both shipped v0.3.1/v0.3.2 installers → Linux
  should still be fixed; a Windows-only live confirm is pending.
- Mechanism: `winforms.BrowserView.instances` → `BrowserView.browser`
  (`EdgeChrome`) → `webview` (`WebView2`). `CoreWebView2` is only reachable on
  the UI thread, but `events.loaded` callbacks run on `threading.Thread`
  workers (pywebview `event.py`), so the FIRST attempt at `wv.CoreWebView2` threw
  "CoreWebView2 can only be accessed from the UI thread" / E_NOINTERFACE and
  silently no-op'd (that's why the bug persisted even with the handler in place).
  Fix: marshal the install onto the UI thread via `wv.Invoke(Action(...))` and
  poll (up to ~4s) until the controller is ready, then detach
  `edge.on_new_window_request` and attach ours which `set_Handled(True)` +
  `ExecuteScriptAsync('window.__su1raOpenInPane(uri)')`.
  (First iteration wrongly relied on a `CoreWebView2InitializationCompleted`
  hook subscribed at `loaded` — that signal already fired during window creation,
  before `loaded`, so it never re-armed.)
- Verified: py_compile clean; pythonnet `+=`/`-=` bound-method detach/attach
  works (tested against real System.Timers event); winforms/edgechromium import
  on this box with renderer=edgechromium; the detach→attach→route logic passes a
  faithful simulation (default handler replaced, JS injected, handled set);
  `import gi` fails on nt confirming the WinForms route fires. NOT live-verified:
  the install-once log line needs a fully-rendered interactive desktop session —
  `events.loaded` (which drives the install) does not fire in a headless/
  background shell (the JS bridge `_pywebviewready`→`loaded` handshake needs the
  app page to render). Needs a user click-through on the Windows desktop, plus a
  Linux click-through to confirm no GTK regression.

## 2026-10-16: wiki "never blocked" mystery — backend egress behind Cloudflare WARP
- User report: `/web` showed `?` + "checking page..." + NO summarize button on
  Wikipedia, and "wiki is never blocked, why this time". Root cause is NOT code:
  this box's Python/httpx egress is routed through Cloudflare WARP — `cf trace`
  shows `ip=2a09:bac1:...` (WARP IPv6 range) and `api.ipify.org` gives
  `104.28.225.167` (Cloudflare). Wikipedia 403s the WARP/datacenter egress for
  EVERY endpoint/UA/PATH (article, Main Page, REST API `page/summary`, mobile
  es, control example.com ✅ 200). WebView2 iframe renders wiki fine because the
  browser stack takes a different network route → the divergence.
- Why "a first": WARP routing (mode / point-of-presence) shifts — when the same
  egress previously went over a non-flagged path the backend summarize worked.
  Also: backend summarize for an IP-403'd page was ALWAYS going to fail; it just
  had never hit a Wikipedia-flagging WARP path before. This is environmental,
  not a %gegression.
- Fix (UX, still worthwhile): now such pages show `✗ probe` badge + a
  "couldn't probe from the backend (unreachable/blocked) — iframe may still
  render it" note, and STILL show `[ summarize page ]` (best-effort) instead of
  a dead-end `?`/"checking page". Pressing it on a genuinely-blocked page
  502s with the clear httpx message surfaced as a `// could not summarize`
  chat line (App.jsx `pushSystem`). Iframes already power the visible page.
- Files: `frontend/src/components/ArtifactPane.jsx` (state machine: `inconclusive`
  = info present, not html/js/blocked → `✗ probe` + best-effort button),
  `frontend/src/index.css` (`.browser-note-probe`). Backend unchanged.
- Lesson for later: backend `httpx` fetch can NOT be trusted as the arbiter of a
  page's summarize-ability when the machine egress is WARP/VPN/datacenter — the
  iframe is the reliable render. A future "summarize from the pane's DOM" (option
  C, parked) is the only way to summarize WARP-blocked origins.

## 2026-10-16: pane adblocker + page screenshot-to-vision + summarize fallback
- **Adblocker (pane-only):** `/api/page/view?url=` rewrite proxy added in main.py.
  Existing sandboxed cross-origin iframe could never be adblocked from the parent
  (can't touch its DOM), so the pane loads through the proxy when `ab` toggle is
  on: it fetchs the page server-side, injects `AD_BLOCK_CSS` (a consent/DFP/ad-tag
  selector list) into `<head>`, strips the worst ad scripts/iframes & empty ad divs
  (`_strip_ad_dom`), and serves the cleaned HTML. Verified live against
  example.com (200, blocklist injected). Caveat: uses the backend httpx egress →
  same WARP/403 limit as summarize on Wikipedia-adjacent pages; adblock shows
  "on" but the iframe falls back when fetch fails. Frontend `ab: on/off` toggle in
  the pane bar; `frameSrc = /api/page/view?url=…` when on.
- **Page screenshot → vision:** `Su1raBridge.capture_pane()` added in desktop.py
  (Windows/EdgeChromium best-effort via `CoreWebView2.CapturePreview` → WIC
  MemoryStream → base64 PNG; returns '' when unavailable/GTK). Frontend: `[ capture ]`
  button in the pane bar calls it; `summarizePage({captured})` in App.jsx base64→
  File→`api.uploadAttachment`→staged as `extraAttachments` (new `send` opts
  option) + sends "This is a screenshot of the current browser page…" to the
  vision model. `send()` grew `opts.extraAttachments` so an upload can ride the
  same message without touching the pending-attachments queue.
- **Not yet live-verified (needs user's desktop, same as the EdgeChromium nav
  handler):** the actual `CapturePreview` call (interop, UI thread) and the full
  capture→vision round-trip. The adblock proxy IS verified via curl.
- Note: `_store_attachment` was accidentally deleted during the edit and restored
  verbatim from git (upload_attachment / from-path intact). Verified: no dups.

## 2026-10-16: capture screenshot CRASHED app — root cause + async redesign
- User hit `[ capture ]` (new pane-screenshot button) → app froze/crashed ("no
  response"). Root cause: first `Su1raBridge.capture_pane()` called
  `CoreWebView2.CapturePreview(Png, stream)` + `time.sleep(0.2)` + a synchronous
  `stream.Read` DIRECTLY on the pywebview js_api bridge thread. But js_api methods
  run on the UI thread, and `CoreWebView2.CapturePreview` is ASYNC with its
  completion handler ALSO on the UI thread — so blocking the UI thread in
  time.sleep prevented the completion from ever running → deadlock/freeze. (Same
  class of bug AGENTS.md already warns about: never block the UI thread.)
- Fix (desktop.py `capture_pane`): can't await UI-thread completion from a
  UI-thread bridge. Redesigned to fire-and-forget: start a WORKER thread to issue
  `CapturePreview` (marshaled to the UI thread via wv.Invoke), wait on semaphores,
  read the PNG via a pythonnet `ICoreWebView2CapturePreviewCompletedHandler`
  (Invoke runs on UI thread), then push the base64 to the frontend via
  `window.evaluate_js("window.__su1raCaptureResult(...)")`. The bridge method
  RETURNS IMMEDIATELY — no blocking, no freezes.
- Frontend (ArtifactPane.jsx capturePage): registers `window.__su1raCaptureResult`
  callback + calls `capture_pane()` fire-and-forget; shows `[ snap... ]` until the
  callback or an 8s timeout. Removed the `finally { setCapturing(false) }` that
  would've killed the spinner before the async result arrived.
- Still user-verify: whether `ICoreWebView2CapturePreviewCompletedHandler` imports
  + `CapturePreview` produces a real PNG through this interop on the Windows box.
  If it 8s-timeouts, capture degrades gracefully (no crash) — the interop is the
  only open question. Backend + frontend both compile/build.

## 2026-10-16 (late): web batch IMPLEMENTED — ImageGrab capture, casual-think root cause, adblock re-verify
- Continued from the handoff doc `report/report/web-features-next.md` (now marked
  RESOLVED). All uncommitted; user click-through pending before the batch commit.
- **A. Screenshot — PrintWindow deleted, ImageGrab shipped.** `desktop.py.capture_pane`
  now: worker thread → `PIL.ImageGrab.grab()` (full virtual screen) → crop to the
  WinForms CLIENT area via `GetClientRect` + `ClientToScreen` + virtual-screen
  metrics, scaled by `f = shot.width / gsm(SM_CXVIRTUALSCREEN)` (logical→physical;
  primary-screen fallback). Pane rect from the frontend ({x,y,w,h} CSS px; dpr
  now IGNORED — the measured f is the real scale) crops further, clamped inside
  the client box; without it the full client area is delivered. PNG → base64 →
  `window.evaluate_js("window.__su1raCaptureResult(...)")` from the worker (never
  the UI thread). PowerShell subprocess + tempfile paths removed. Mechanics
  verified on the live desktop against a real window: grab 1920x1200, client box
  (1,31,785,1167) inside grab, pane crop 600x400, valid PNG. `pillow>=10.0.0`
  added to `backend/requirements.txt` (PIL already in `su1ra.spec` hiddenimports).
- **B. Casual "thinking" leak — ROOT CAUSE PROVEN (model, not the app).** Live
  reproduction through the app's own `/api/chat` route (`SU1RA_DEBUG=1` backend,
  fresh casual conv, `think:'off'`):
  - The log line (`main.py:1596`, `model_supports_think`, cached `/api/show`
    template probe in ollama.py): `model=abminicpm52b:latest think='off'
    (body='off' conv=None) code_mode=False think-toggle-supported=False` — the
    request DOES carry think false; suspects 1–2 (stale send path / legacy
    default_think) are REFUTED.
  - `abminicpm52b:latest` = `minicpm5-2b-abliterated-IQ4_XS.gguf` (1.42 GB
    GGUF-only import). `/api/show` (POST in ollama 0.40.1): template `{{ .Prompt }}`,
    capabilities `['completion']` — NO `{{ if .Think }}` construct, so Ollama
    ignores the think param. Verified live: identical ' thinking' preamble with
    `think:false`, with the field omitted, and with a system directive begging it
    not to reason. The preamble arrives in the CONTENT channel (not the
    `thinking` field), so stream_chat's field detection never collapses it; the
    earlier user session (chat 65 msg 496) degenerated — 2610 chars of reasoning,
    NO answer (ends "...Couple, Couple, Couple").
  - Fixes: (i) `ChatView.splitThinking(content, strictClose)` — a FINAL message
    whose ' thinking' opener has no ' response' closer renders as content (the
    model really wrote it; the answer is no longer swallowed inside an unclosed
    think block). Streaming keeps the lenient rule (no raw-thought flashing);
    properly closed think blocks stay collapsed; App.jsx:1256 artifact extraction
    uses strictClose too. 7-case node harness verified. (ii) The debug log itself
    (per the handoff's concrete step): think resolution + `think-toggle-supported`
    verdict with a warning when think-off can't be honored.
  - **No request-level lever stops this model thinking.** User-visible options:
    switch the casual loadout model to a qwen3-family one (honors the toggle;
    reasoning lands in the collapsible field), or keep MiniCPM and accept the
    preamble as part of its output (now visible rather than hidden).
- **C. Adblock** — `/api/page/view` re-verified via curl (200; blocklist `<style>`
  injected in `<head>`). In-app `ab: on` click-through still pending (uses the
  backend httpx egress → WARP/403 caveat unchanged).
- Model inventory correction: the box now has ONLY `abminicpm52b:latest` +
  `Qwen3.8-9b:latest` (`manifests-v2/ollama.com/library/`); the earlier
  qwen3.5:0.8b / gemma4:e4b / deepseek-r1:1.5b list was stale. Ollama 0.40.1.
- Frontend rebuilt (vite build ok, 4.0s). Test conversation 67 created during the
  e2e was deleted via the API; test temp files removed.
- NEXT for the user: click through the desktop app — [ capture ] →
  screenshot lands in chat as an image; casual /web summarize with think off
  (the ' thinking' preamble now renders as visible content, not a dead think
  block); `ab: on` on a fetchable page. Then commit the batch.

## 2026-10-17: think blocks never collapse — splitThinking rewritten back to <think> markers (+ unclosed-tail blank-line split)

- **Symptom:** model reasoning rendered as RAW literal text in chat (e.g. `<think>…</think>`
  visible inline, the " thinking" spelling in earlier notes is an artifact of the angle
  brackets being eaten when pasting into a chat UI), in /build think-on and believed /casual
  too. Desired: reasoning ALWAYS inside the greyed "▸ thinking · N chars" block.
- **Root cause (corrects the 2026-10-16 diagnosis):** commit `6e955e6` rewrote
  `ChatView.splitThinking` to search for the 9-char strings `' thinking'` / `' response'`
  while keeping the old `? 8 : 7` slice lengths. But those strings NEVER occur in real
  content — `ollama.py stream_chat` emits `<think>\n` / `\n</think>\n\n` / `\n</think>`
  (ollama.py:553/563/582) and app.db stores exactly that (verified: marker census over
  messages — `<think>` present, `' thinking'` count ZERO; pre-`6e955e6` code searched
  `<think>`/`</think>`). So after `6e955e6` NOTHING ever matched: no think section ever
  collapsed and every reasoning block rendered raw. The off-by-two leak and the strictClose
  rule from the old diagnosis were real but secondary — a literal 9-char fix would have
  changed nothing on screen.
- **Fix (ChatView.jsx, `splitThinking` — signature kept):** markers back to
  `<think>`/`</think>` (existing `? 8 : 7` ternary is now CORRECT: 7=`<think>`, 8=`</think>`).
  Unclosed `<think>` tail: while streaming, collapse the whole tail (lenient rule — no raw
  flash). On the final render (strictClose=true) the tail still collapses but splits at its
  LAST blank line (`\n\n`) so a real answer following the reasoning stays visible as content;
  no blank line → collapse everything (models separate reasoning from the reply with a blank
  line). strictClose no longer renders reasoning as content — the original MiniCPM complaint
  (whole reply hidden in think) is solved by the blank-line split, not by un-collapsing.
  Comment block re-documented. Nothing else touched (ThinkBlock CSS, sysp.txt, backend all
  unchanged). App.jsx:1256 artifact bridge keeps working: the answer after the split is still
  a non-think part; reasoning-only tails no longer leak reasoning fences into the artifact
  extractor (strict improvement).
- **Verified:** (1) `node report/report/repro-split-thinking.mjs` — 19/19 PASS (closed block
  no-litter, reopened think, unclosed+blank-line+answer final AND streaming, unclosed no
  answer, multi-paragraph last-boundary trade-off, `' thinking'` mid-sentence prose untouched,
  stray `<think>` in prose, think-only, empty/null, default-arg parity, artifact-bridge
  reachability, no raw markers in any part). (2) `npm run build` ok
  (`dist/assets/index-BHnOaJl4.js`). (3) Bundle fingerprint: minified
  `function FP(t,e=!1)` contains `indexOf("<think>")` / `indexOf("</think>")` + the
  `lastIndexOf("\n\n")` split; `indexOf(" thinking")` absent. (4) LIVE e2e: started
  desktop.py (backend :8000 + ollama 0.40.1 up), Qwen3.8-9b build-mode think-on reply
  committed `<think>…</think>` content; that exact committed string through the SHIPPED
  minified FP → [THINK 837 chars, no raw markers] + [CONTENT "The capital of Australia is
  Canberra."]; second turn with a tool request split the same way (THINK + python-fence
  CONTENT). Native tool_calls strand not reproducible on demand with this model (it used the
  fenced-python fallback, which closes the block) — unclosed shapes covered by the harness.
  Browser MCP permission not granted, so visual click-through in the window is the user's
  step (tree left uncommitted for it). Test conversation 78 deleted via API; temp files
  removed; stray `.abacusai/temp/image_conv.jpg` deleted.
- Model inventory note: box NOW holds `AbGem4-e2b:latest` + `Qwen3.8-9b:latest`;
  `abminicpm52b:latest` is GONE — the casual-think-leak mitigation (switch casual loadout to
  a think-honouring model) may already be moot; casual loadout model setting should be
  re-checked in /settings.

## 2026-10-17 — request_resources + resource cart (RAG ground-truth loop) — BUILT, awaiting click-through

User's "resource request" task (prompt A) + the prior planner's verified plan (prompt B) —
the model can now ASK the user for authoritative reference material, and the /web pane has
a cart to deliver it. Goal: kill hallucinated API signatures/types/flags on small models by
giving them real docs mid-build. All of prompt B's codebase claims verified against the
working tree first; every anchor matched.

- **store.py:** `resource_requests` table (conversation_id, items JSON, fulfilled_at) +
  `create/get_pending/fulfill_resource_request`; `max_attachment_idx(conversation, kind)`.
  **Numbering fix (user-approved):** `attach_to_message` seeds per-kind counters from
  `MAX(idx)` of LINKED rows (was `counters = {}` per message → a SECOND doc/image batch in
  one chat restarted at [doc 1] while read_document numbered conversation-wide → labels
  collided); the chat handler's label math uses the same base. Also fixed
  `get_attachments_for_conversation` ORDER BY: linked rows (idx>0) first by idx, then
  pending (idx=0) — read_document's doc N must equal the labeled [doc N] (unlinked used to
  sort FIRST and steal doc 1).
- **main.py:** `request_resources` tool (7th build tool; normalize-don't-reject — single
  dict/bare string accepted, junk dropped, clamp 10; teaching ValueError → "[request_resources
  rejected: ...]" tool text). Dispatch branch fulfills nothing itself — it records the
  request; the tool result teaches stop-and-wait. NEW endpoints:
  `GET /api/context/resource-request?conversation_id=` (poll target) and
  `POST /api/context/cart/send` — fetches each item RAW first (150k cap via
  `documents.fetch_page_text`, concurrent, per-item errors never fail the batch;
  js_rendered → per-item error), summarize mode = one-shot non-streaming
  `{ollama}/api/chat` through the conversation's own model (~600 words, verbatim
  signatures kept; ANY failure falls back to raw text + meta.summarize_fallback), stores
  `kind="document"` + `meta.source="context_resource"` (rides the EXISTING [doc N] /
  read_document / attach_to_message machinery — no parallel system), screenshots accepted
  as base64 PNG image items (kind="image" → normal image path; UI button parked —
  lowest-priority piece). Doc numbers returned from `max_attachment_idx` base so the
  synthetic send's labels line up. Empty items = the Skip path (fulfill, nothing sent).
  Build directive gains a REFERENCE DISCIPLINE paragraph (call request_resources for
  external APIs/format specs/protocol details before writing code; NOT for stdlib/
  run_python-verifiable/already-provided topics; STOP after calling; [doc N]s are
  authoritative). sysp.txt untouched. Unknown-tool list updated.
- **Frontend:** api.js `getResourceRequest`/`cartSend`. App.jsx: cart state (localStorage
  `su1ra_cart`, survives restarts), 1.5s poll on activeId (silent on errors; a NEW request
  announces once via pushSystem), `addToCart` (dedupe by URL), sendCart (creates a chat if
  none active via a new `opts.convId` override on send() — avoids the closure-stale
  duplicate-conversation trap, then a synthetic user message "Resources provided per your
  request — use read_document to consult them." rides `extraAttachments`; doc numbers come
  from the server-side label prefix, never computed client-side), skipCart (fulfill +
  "User declined..." send). ArtifactPane (browser mode): `[ add to cart ]` beside
  `[ summarize page ]` (summarize flow untouched), `[ in cart ]` when URL already staged;
  cart panel below the foot (per-row raw/summarize select + remove + clear) and a
  `! resources requested` banner listing topic/why/search_hint with send/skip actions.
  index.css: .cart-panel/.cart-box/.cart-item/.resource-banner terminal styles.
- **Verified:** `report/report/repro-resource-cart.py` (temp APPDATA, scripted stub
  stream_chat + local HTTP stub for the page + the one-shot summarize): 30/30 PASS — tool
  call through the real generator, poll endpoint, cart send (raw verbatim + summarize via
  the conversation's model + per-item errors for refused-conn/bad-scheme + screenshot
  image), skip path, second batch CONTINUES at [doc 3], labels [doc 1][doc 2] on the
  synthetic message, linked idx 1,2, read_document(doc=1) returns the carted page,
  normalize-don't-reject cases, directive present in the code-mode sysprompt.
  `npm run build` ok (dist/assets/index-CQXm0pcq.js + index-D9feE88i.css contain the
  cart strings). Unproven: live click-through in the desktop app (poll→banner→/web→cart→
  send→[doc N] in a real chat) — user's step; commit waits on it per house discipline.
  [ capture → cart ] parked (backend accepts image items already).

### 2026-10-17 later — user click-through found 2 things (screenshots in .abacusai/temp)

- **image (4) — model broke its tool-call template → turn "abruptly stopped":** Qwen3.8-9b
  printed its RAW training-format tokens as CONTENT (`<|tool_call|>call:read_document[doc:1]
  <|tool_call|><|tool_response>  Unben`) right after the stop-and-wait round trip. Ollama
  produced no tool_calls delta; the content-fallback only accepted bare/fenced JSON → no
  match → the loop ended the turn with the garbage as the final answer, while the model
  believed the call succeeded and "waited for the document content" forever. FIX (backend
  healing in detect_content_tool_call): strip leaked `<|tool_call|>`/`<|tool_response>` +
  think markers, then scan (last match wins) for `call:NAME[k:v,...]` / `NAME({...})` /
  `NAME(k=v)` shapes with NAME ∈ TOOLS; k:v pairs coerced (int/float/bool). The healed call
  runs, its text is consumed (nothing ugly renders), the model gets its tool response.
  Unknown names / plain prose never heal (39-check harness incl. 8 healing cases: ALL PASS).
- **images (2)+(3) — "not truly convenient":** added the composer RESOURCE STRIP (Composer.jsx,
  poll-fed pendingRequest): `! resources requested — model is waiting` with per-item
  `[ find in /web ]` buttons (openBrowser(toUrl(hint||topic, engine)) — same UX as
  `/web <query>`), `[ send cart (n) ]` / `[ skip ]` inline at the input. The full loop is
  now one click each without touching the pane chrome. Rebuilt dist
  (index-WjwYUDGt.js + index-C1jR8lXj.css). STILL awaiting user click-through.

### 2026-10-17 evening — round-3 batch (user confirmed cart works "great")

Four follow-ups, all verified by the extended harness (58 checks ALL PASS) + dist rebuild:
- **snap to cart:** ArtifactPane capturePage(dest) — 'chat' (old behavior) | 'cart' (new
  `snap to cart` button): the PNG lands in the cart as a kind:image item (title
  `<page>-snap.png`), ships through /api/context/cart/send like any image item. Cart rows
  show `screenshot` instead of the raw/summarize select.
- **new chat -> workspace root:** newChat() + startModeChat (BOTH branches: fresh create and
  empty-chat retag) call resetToWorkspaceRoot() = saveSettings({activeProject: ''}) — a new
  chat never begins inside the last project; the model gets the /mkdir+/cd guidance instead.
- **editor delete:** POST /api/editor/delete {path} (validated by _editor_rel_path; root
  refused, traversal refused, dirs = shutil.rmtree) + per-row `−` button in the scratch
  explorer (two-click confirm: − -> `sure?` — window.confirm is unreliable in webviews).
  Deleting the open file resets the buffer to untitled.py. USER-side tool only — the
  model's workspace tools still have no delete (by design).
- **/logsave [md|json|txt]:** POST /api/conversations/{id}/export — writes
  <workspace_root>/su1ra-logs/<title>-<stamp>.<ext>. md: ## USER/ASSISTANT/TOOL #n headers,
  thinking rendered as a highlighted `> **◈ thinking**` quote block; json: `thinking` as its
  own field per message; txt: ~~~~ thinking ~~~~ / ~~~~ answer ~~~~ sections. Think split =
  THINK_RE server-side (mirrors splitThinking; NOTE: never spell a literal think opener in
  agent tool calls — the pipeline eats it; concatenate "<"+"think>").
- **filled buttons:** .btn-solid (+ .ghost/.done) replaces [ bracket ] chrome on the NEW
  surfaces: scratch explorer (+file/+dir), browser foot (summarize page / snap to cart /
  add to cart), composer resource strip, cart panel. Pre-existing pane chrome
  (editor head save/copy/run/close etc.) untouched — say the word to roll it app-wide.
- GOTCHA hit: editor_root() is ~/Documents/.scratch, NOT workspace-root-relative — the
  harness monkeypatches main.editor_root into the temp dir (first run wrote del-me into the
  real scratch; cleaned up).

### 2026-10-17 night — BLACK SCREEN after /build: root-caused + fixed (reproduced in a real browser)

User hit a full blackout on /build. Repro'd on a throwaway backend (:8011, temp APPDATA) +
bundled ollama via the browser MCP: `Uncaught TypeError: Cannot read properties of undefined
(reading 'slice')` → React unmounts → the near-black body bg is all that's left.
- ROOT CAUSE (pre-existing landmine, `git show HEAD` confirms the line is old): the
  component's `saveSettings` called **`setAccent(newAccent)` UNCONDITIONALLY** — every
  caller until now passed an accent (SettingsModal), so it never fired. My
  resetToWorkspaceRoot() is the FIRST no-accent caller on the /build path → setAccent
  (undefined) → the `[accent]` effect re-runs → applyAccent(undefined) → hexToRgb
  `hex.slice(1)` throws.
- Timing gotcha: the crash needs ollama REACHABLE — `setStatus(await api.getStatus())`
  throws before setAccent when the engine is down, so a dead ollama masks the bug. That's
  why it looked like /build "sometimes" killed the app.
- FIX (both layers): `if (newAccent !== undefined) setAccent(newAccent)` (matches the
  neighboring brightness/contrast guards) + `applyAccent`: `hex = hex || DEFAULT_ACCENT`
  (defense in depth — theme.js now tolerates a falsy hex everywhere).
- VERIFIED in the served UI (minified dist, model Qwen3.8-9b selected, ollama up):
  /build → /casual → /build → /newchat — zero errors, app alive, active_project reset to ''
  (the workspace-root fix works too). GOTCHA for browser repro: the webview caches
  index.html — a reload can serve the OLD bundle; cache-bust with ?v=N and check the asset
  hash. taskkill //F gets slash-mangled by the POSIX shell — use PowerShell Stop-Process.

### 2026-10-17 late — "stop pasting code in chat": FILE-FIRST delivery rule (build mode)

User frustration: build-mode models dump full code blocks in chat instead of writing files
into the project. Levers (prompt-level, appended directive only — sysp.txt SACRED/untouched):
- `file_first` HARD RULE now OPENS the build directive: deliverable = FILES; ws_cd + ws_write
  FIRST, before explaining; explicitly overrides sysp.txt's "deliver a runnable script"
  phrasing (the script IS a file); run to verify via run_python; reply = ONE line
  (what + path); full code in chat = FAILURE (chat snippets ≤ a few lines only when the
  user asks about a specific point).
- Per-turn auto-context injection (the part small models actually re-read every turn) now
  ends with `[reminder: deliver FILES (ws_write) — code pasted in chat is a failure]` —
  BOTH branches (project listing + no-active-project guidance).
- Harness +2 checks (61 total, ALL PASS): FILE-FIRST + reminder present in the effective
  code-mode sysprompt. Real-model behavior check (does Qwen3.8 actually comply) = user's
  click-through.

## 2026-10-19: think levels (off/low/med/high/ultra) + history think-strip — IMPLEMENTED, awaiting click-through

User ask: "manage thinking levels — low, med, high, ultra — the model thinks too much and
runs out of ctx." Discovery first: `store.THINK_VALUES`/`normalize_think` and
`ollama.normalize_think_param` ALREADY passed level strings through — only the surface
(on/off toggles, `/think on|off|auto`, build hardcoded think-on) collapsed them.

- **Levels:** canonical = Ollama's `off/low/medium/high/on` (ultra == on, uncapped — Ollama
  has nothing above high; on/max/ultra all map to true). Aliases in `store.THINK_ALIASES`
  (med, ultra, max, true/false, 0/1); error message updated. `normalize_think_param`
  docstring documents the honest semantics: level strings only BUDGET reasoning on
  level-aware templates (gpt-oss family); a bool-only template (`{{ if .Think }}`, qwen3
  family) treats the string as truthy = plain on — no 400, silently "on" — so for THIS
  box's Qwen3.8-9b, `/think off` is the only real lever (said out loud in the /think menu
  and settings notes). No prompt-hacks, no template probing — the existing
  model_supports_think debug log covers diagnostics.
- **Backend:** main.py `build_history` now STRIPS the leading `<think>…</think>` from
  assistant rows (`THINK_STRIP_RE`, anchored `^\s*<think`, lazy to `</think>` or `\Z` —
  unclosed dead-stream tails drop too; a literal `<think>` inside code the model wrote
  mid-answer survives because the strip is leading-only). DB/display//logsave keep full
  text. The tool loop's in-memory `working` list is built from history once per request,
  so past-turn reasoning is gone while the CURRENT request's rounds keep their reasoning.
  History scope was already per-conversation (user asked: /newchat never carries older
  chats) — this fixes accumulation WITHIN a chat. Settings: GET/PATCH gain
  `loadout_code_think` ('' → build default, now **med** instead of hardcoded on);
  `loadout_casual_think` validation switched to normalize_think (levels legal, '' clears).
- **Frontend:** App.jsx THINK_LADDER/THINK_ALIASES/thinkLabel/thinkNote module helpers;
  loadout state + boot read `loadout_code_think` (default med); send()/header//modes/
  /casual-echo resolve per-chat → per-mode default via the same expression; saveSettings
  gained loadoutCodeThink and stopped coercing think values to on/off. `/think` rewritten:
  BARE = the full ladder menu (system `<pre>` keeps alignment) with ▸ on the current
  level + a one-line note per level + the bool-only caveat; `/think <level>` persists
  per-chat, or when NO chat is open writes the CURRENT mode's loadout default (build
  wrote casual before — fixed). SettingsModal: shared `ThinkLadder` (5 ghost buttons,
  canonical values, UI words off/low/med/high/ultra) in BOTH layouts for BOTH modes;
  autosave deps + payload updated; build note says "default med · bool-only models treat
  low–ultra as on · /think off to disable". `.think-toggle` gets flex-wrap (5 buttons in
  a narrow column). /help /think row updated.
- **Verified:** `report/report/repro-think-levels.py` (temp APPDATA, TestClient) —
  normalize aliases ×15, think_param mapping ×13, settings PATCH/GET round-trip (med →
  canonical medium; high on casual; banana → 422; auto → ''), per-chat think level create/
  update, build_history strip (closed block, unclosed tail, mid-code survivor,
  non-leading block kept, tool_calls preserved, plain untouched). ALL PASS.
  Regressions: repro-mode-prompts (19), repro-tool-loop (10/10), repro-resource-cart
  (30) ALL PASS; repro-split-thinking.mjs 19/19 (ChatView untouched). `npm run build` ok
  (index-DCPdw0Qb.js contains the ladder strings).
- NOT verified live: ollama was down during the session — no real generation through a
  level string (low/med/high against Qwen3.8-9b → expect "acts as on", no error; gpt-oss
  models not on the box). User click-through: /think menu render, settings ladder,
  ctx-time difference on a long build chat after the history strip.
- Chat-naming request (every chat titled "hi"; wants user naming and/or AI labels) —
  DISCUSSED, deliberately deferred to the next batch (title = first message content[:60];
  plan: /rename + optional auto-title after the first exchange).

## 2026-10-19 (same session): chat naming — /rename + AI auto-title, IMPLEMENTED

User ask (from the think discussion): every chat is labelled "hi" — wants manual
naming and/or AI labels. Root cause found: the chat handler stamped
`title = content[:60]` from the FIRST USER MESSAGE (main.py ~2057), so a chat
opened with "hi" stayed "hi" forever.

- **Design: priority manual > AI > derived.** (1) Instant derive still happens on
  the first message but through `derive_title()` — whitespace-collapsed single
  line, 48 chars (raw [:60] could carry newlines into /chats). (2) NEW
  `POST /api/conversations/{id}/auto-title` — runs `generate_chat_title()` on the
  chat's own model: one-shot non-streaming /api/chat, **think:false** (a thinking
  model would burn a minute on a title), num_predict 32, temp 0.3, 20s timeout;
  `_clean_llm_title()` strips <think> wrappers (incl. unclosed), "Title:" labels,
  quotes, takes the first line, caps 60; ANY failure (server down, timeout, empty)
  → derived fallback; NEVER raises. Prompt: 2-6 words, name the concrete subject.
  (3) NEW `/rename <title>` (bare = usage + current title) — PATCHes the
  conversation; the PATCH handler stamps `titled_manually = 1` (new column, ALTER
  migration DEFAULT 0) and from then on NOTHING auto-titles the chat.
- **Frontend trigger:** `firstExchange` = no user/assistant messages in state at
  send() time (command echoes/tool lines don't count; a /clear makes the next
  exchange "first" again — clear_conversation_messages now also resets
  titled_manually). Fired right after the stream's finally (natural abort skip —
  fetch aborts propagate), fire-and-forget, response patches conversations state
  so the header + /chats update live without a refetch. Skips entirely on the
  redo/edit path (messages present) — the derive covers those. Old chats already
  titled "hi" are NOT retro-fixed (no empty moment); /rename them.
- **Verified:** report/report/repro-chat-naming.py (temp APPDATA, TestClient,
  generate_chat_title monkeypatched): derive collapse/cap/empty, cleaner cases
  (quotes, label, think wrapper incl. unclosed, first-line, collapse), AI title
  applied + persisted (source=ai), fallback (source=derived), manual freeze
  (source=kept), empty chat kept, /clear resets title+flag, empty assistant row
  doesn't count. ALL PASS. Full battery re-run after npm build: think-levels,
  mode-prompts (19), tool-loop (10), resource-cart (30), split-thinking (19/19).
- NOT verified live: a real AI title needs ollama up (down this session) — click
  through: open a chat, say something real, watch the header retitle a few seconds
  after the reply; /rename a chat and confirm it never changes again.

## 2026-10-19 (same session): which models are level-aware — verified from source + live /api/show

User asked which models understand think levels. Started the bundled engine (0.40.1,
left running) and probed /api/show templates for everything installed, then read
ollama/ollama main's renderer layer (model/renderers/*.go — templates moved to Go).
- **On the CURRENT bundled engine (0.40.1): only the gpt-oss family** (gpt-oss:20b/
  120b/safeguard — harmony format) maps Think to low/medium/high. Everything else is
  bool-only: live probes showed ornith-1.5:9b's template has `<think>` passthrough but
  no `.Think` level branch; qwen3.5:0.8b's template ignores .Think entirely.
- **On ollama main (renderer layer, newer than 0.40.1):** harmony → low/medium/high
  (default medium); qwen35 renderer's **3.8 variant** → false/low/medium/xhigh (default
  **xhigh** — unsupported strings fall to the DEFAULT, so our ladder "high" would land
  on xhigh = heaviest; low/med fine, ultra(=bool true) fine); **glimmer** →
  false/low/medium/high/max (default high — a native 5-rung ladder matching ours);
  nemotron3nano v3.5 → false/true/"medium". All other families bool-only (incl. plain
  qwen3.5 / ornith → matches the live probe).
- Practical: pull **gpt-oss:20b** for a truly level-aware BUILD model on this engine
  (~13 GB MXFP4, fits alongside a 9B). Engine upgrade (newer bundled ollama) unlocks
  Qwen3.8 levels (mind the high→xhigh default-fallback) + glimmer's full ladder.
  Until then, `/think off` stays the only ctx lever for the bool-only models on the box.

- **16 GB reality check (same day, user-corrected):** none of that fits this box.
  gpt-oss:20b ~13 GB weights (no headroom on 16 GB unified Arrow Lake once
  Windows/iGPU/KV take their share); official qwen3.8 starts at 27B (18 GB q4 —
  no 9B exists; the Qwen3.8-9b that was installed was a community distill with a
  baked-in template that bypasses renderer level detection — treat bool-only);
  glimmer = community muse-glimmer, 30B; nemotron-3-nano:4b (~2.5 GB q4, fits)
  is the 3.0 family → bool-only (levels need family `nemotron-3.5-nano`, not in
  the library). Conclusion: on THIS machine /think off + the history think-strip
  are the only real levers today; the level ladder is forward-compatible for a
  future bigger box or library additions.

- **Correction + live A/B (user challenged "does qwen3.5 9b really lack tiers"):**
  official `qwen3.5:9b` DOES exist in the library (q4 ≈ 6 GB — my earlier "nothing
  small" framing was wrong on the size front). It still has NO level tiers, now
  proven three ways: (1) qwen35.go v0.40.1 — default variant Thinking() =
  {false, true}; the effort-instruction strings (low → "keep your thinking brief",
  xhigh → "think carefully...") are injected ONLY under `variant ==
  qwen35Renderer38` (call-site gate, ~line 221). Notably 3.8's "levels" are
  themselves just SYSTEM-PROMPT guidance, not hard token budgets. (2) Live on the
  bundled engine: qwen3.5:0.8b think:"low" → 1122 thinking chars (≡ on, more than
  true's 935); (3) ornith-1.5:9b think:"low" → 288 chars (≡ on), think:false → 0
  both. Family is on/off, period. Optional follow-up if wanted: since 3.8's tiers
  are prompt instructions, the backend directive could mimic them for bool-only
  models (soft "levels as guidance") — user said no prompt-hacks unless asked.

## 2026-10-19 (same session): prompt-based effort levels — IMPLEMENTED + LIVE-VERIFIED

User approved the prompt-guidance lever after the "even Qwen3.8's tiers are just
injected guidance" finding. Design mirrors ollama's own renderer:
- `main.THINK_EFFORT_PROMPTS` (low/high strings, phrased after ollama's
  qwen35.go lines) + pure `apply_think_effort(sys_prompt, think)` — normalize
  (junk → no injection, never raises), append for low/high only (medium = model
  default, ultra = uncapped — no line, matching ollama's choice).
- Chat handler: applied LAST in the sys_prompt assembly (after the build
  directive + auto-context), BOTH modes — in casual the guidance line may be
  the whole system prompt (casual ships empty by default).
- UI honesty pass: /think menu caveat now "low/high add effort guidance to the
  system prompt · level-aware templates (gpt-oss, qwen3.8) budget them natively
  · off is the hard off"; SettingsModal notes updated (all four layouts).
- Harness: repro-think-levels.py +12 cases (append for low/high, no-op for
  med/medium/off/on/ultra/None/auto/''/banana, empty-sysprompt case, bool-True
  no-op) — ALL PASS. Full battery re-run after rebuild: mode-prompts 19,
  tool-loop 10/10, resource-cart 30, chat-naming, split-thinking 19/19.
- **LIVE A/B (ornith-1.5:9b, bool-only, think:true, same task + num_predict
  cap):** no guidance → 1855 thinking chars; low-guidance line in system → 116
  (−94%), answer still correct + complete. The ladder now does something real
  on THIS box. Real budget tiering still only on gpt-oss/qwen3.8 templates.

## 2026-10-19 (same session): RX 580 diagnosis + independent Vulkan/iGPU switches — IMPLEMENTED

Friend's RX 580 (gfx803, 8 GB) won't offload: AMD's ROCm dropped GCN years ago and
ollama's Windows AMD path is ROCm-only — the card is invisible there, model falls
back to CPU. Vulkan is the only offload path for Polaris; verified the bundled
engine SHIPS the runner (lib/ollama/vulkan/ggml-vulkan.dll) and llama.cpp Vulkan
has no card-age gate.

User's design call (correct instinct, refined by source): the Vulkan checkbox ALSO
dragged the iGPU in — not via Vulkan itself but because engine_env()'s gpu branch
set OLLAMA_IGPU_ENABLE=1 UNCONDITIONALLY, and Vulkan-path iGPUs are denied by
DEFAULT (discover.integratedGPUAllowedByDefault: CUDA + whitelisted ROCm GFX only)
— so that one line was the whole invitation. Now:
- **Two independent HARD switches** (user request: "same logic, separate options"):
  engine_vulkan + NEW engine_igpu settings; engine_env() in auto+gpu emits
  OLLAMA_VULKAN=1/0 and OLLAMA_IGPU_ENABLE=1/0 per checkbox (cpu still hides every
  backend). Explicit 0s even when off — stock 0.40.x defaults cut both ways (Vulkan
  libs load by default; iGPUs denied by default), so hard switches are the only
  predictable shape. No migration: upgraders on gpu mode with implicit iGPU offload
  must tick iGPU once (owner's box: engine=gpu, engine_vulkan=1, engine_igpu unset
  → TICK IT — Arrow Lake's iGPU is the only GPU there).
- Backend: SettingsUpdate.engine_igpu + GET + PATCH + nothing-to-update gate.
- Frontend: engineIgpu state/boot-read/saveSettings(param→payload→optimistic)/
  modal prop; SettingsModal second checkbox UNDER Vulkan — "Use GPUs via Vulkan —
  for AMD cards ROCm can't see (RX 500/Vega era and older)" / "Allow integrated
  GPUs — tick if the iGPU is your ONLY gpu; untick so a discrete card (RX 580
  etc.) wins over the iGPU"; env-preview refresh effect + autosave deps + build
  payload carry igpuOn; /api/gpu env preview reflects engine_env automatically.
- Verified: report/report/repro-engine-switches.py (temp APPDATA) — 12 checks:
  every auto/gpu × vulkan/igpu combo, cpu all-off dominance, settings round-trip
  (PATCH/GET true+false), empty-PATCH 422. ALL PASS. Full battery re-run after
  rebuild (think-levels incl. effort prompts, mode-prompts, tool-loop,
  resource-cart, chat-naming, split-thinking) — ALL PASS. Frontend build ok.
- NOT verifiable here: no gfx803 card on this box — friend must click through:
  update Adrenalin driver (Vulkan ICD ships with it) → Su1ra /settings → Vulkan ✓,
  iGPU ✗ → [ restart server ] → log shows ggml_vulkan: 0 = Ellesmere [RX 580].
  8 GB card: qwen3.5:4b q4 (~2.5 GB) sweet spot; 9B q4 fits, tight above ~8k ctx.

## 2026-10-19 (same session): build-mode slowness root-caused + fixed — MEASURED

User: "build mode can be pretty slow sometimes." Root cause chain, all verified on
this box (ollama 0.40.1 live, qwen3.5:0.8b, ~2400-token prompt):
1. ollama 0.40.1 renders prompts in Go (renderers) and POSTs to llama-server
   /completion with **cache_prompt: true** (llm/llama_server.go:1657) — llama-server
   DOES keep + restore KV per slot (log: "restored context checkpoint … n_past=3041").
2. Prefix stability is therefore EVERYTHING: byte-identical request → TTFT 0.61s
   (~44k tok/s effective = nothing re-processed); +2 tokens changed at the FRONT →
   TTFT 14.78s at 213.9 tok/s — the ENTIRE prompt re-prefilled. 24x.
3. The OLD auto-context design injected the live project listing INTO THE SYSTEM
   PROMPT every build turn — and any ws_write/ws_edit changes file sizes → the
   system prompt changed → divergence at the TOP of the payload → full history
   re-prefill at ~214 tok/s on most tool turns. "Sometimes slow" = exactly the
   turns after file work.
4. **Fix:** the system prompt is now BYTE-STABLE per mode. The listing rides as a
   TRAILING `user`-role "[context note — auto-attached…]" message after the newest
   outgoing message (request-only, never DB, never the sys prompt; a stable
   listing_note pointer lives in the directive). Turn N's prompt = turn N-1's
   prompt + [assistant reply, new user msg, fresh note] → the KV reuse boundary is
   the tail; per-turn prefill = O(one turn), not O(whole history). Chose role=user
   over system for the tail because qwen3.8's renderer FOLDS non-leading system
   messages into the top system turn (normalizeQwen38Messages) — which would
   re-introduce the top-divergence; user-role renders verbatim in order in every
   template. (In-message injection was rejected for the same reason: stored history
   lacks the tail, so the divergence point would be turn 1.)
5. keep_alive: stream_chat now sends keep_alive:"30m" (payload factored into pure
   `ollama.chat_payload()` for testability) — the default 5m idle unload made every
   turn after >5min of reading pay a full model reload. Mode-switch eviction still
   explicit. NPU inquiry answered: llama.cpp has no NPU backend (shipped libs:
   cuda_v12/v13 + vulkan + cpu) — no [npu] switch built, would be fake; NoLlama
   (aweussom, Ollama-API-compatible OpenVINO server, NPU 10-23 tok/s, 4096 prompt
   cap, no tools) found as the project the user half-remembered — usable TODAY via
   /connect for casual; parked for a possible fplan sidecar engine.
- Harness: report/report/repro-build-cache.py — 16 checks: system byte-stability
  across turns with changing files, fresh trailing note per turn, the prefix-reuse
  property (call N extends call N-1 minus ITS stale note; divergence lands on the
  assistant reply), DB cleanliness, tools/ctx passthrough, chat_payload keep_alive/
  think/num_ctx/no-system-role. Caught + fixed a real UnboundLocalError (ws_tail
  unbound in casual — init moved above the tools branch; repro-mode-prompts
  flagged it). All 7 suites + split-thinking 19/19 green after.
- Live measurement numbers (this box, iGPU): stable-prefix TTFT 0.61s vs
  front-diverged TTFT 14.78s (3032-3033 tokens @ 213.9 tok/s prefill).
- Remaining build-mode levers NOT taken (parked): truncating OLD tool outputs in
  build_history (a big ws_read replays in full every turn — next biggest win after
  this one, but costs the model its earlier tool knowledge), KV cache quantization
  (OLLAMA_KV_CACHE_TYPE), frontend per-delta render throttle (smoothness only).
# Su1ra work session — 2026-12-10 (multi-engine, launch profiles, /term, casual tiers, v0.3.3)

The multi-engine session. Spec: `../multi_engine_support_prompt_v2.md` (v1 was
the earlier draft; both spec docs deleted 2026-12-19 — this log is the record). Everything below shipped in one day, committed as
`70a0339` ("Engine revamp…") + the v0.3.3 release prep on top. Five harnesses
written this session; all nine in `report/` pass; frontend builds clean.

## What the user asked for, in their words → what shipped

1. "Any inference can run on the backend" → the engine layer
2. "Commands tuned to the active engine, uniform up front" → verb_caps + dispatch
3. "AI to work in the terminal" + "manual button to start servers from GUI"
4. "Casual mode can't read docs; what about scipy math?" → tool tiers
5. "Restart app → start llama-server NEVER works" → the port-drift bug (below)
6. "Update README, dilute Ollama-centric text, v0.3.3, remake the executable"

## Built

### 1. Engine layer (`backend/engines/`, task 1)
- `base.py`: Engine ABC + the chunk contract = the EXACT dict shapes
  main.py's tool loop already consumed (`delta` thinking-wrapped, `tool_calls`,
  `stats`, `done`, `error`) + `verb_caps()` + `health()` + `NotSupportedError`.
- `openai_compat.py`: ONE generic adapter for every /v1 server. SSE parsing,
  `reasoning_content`/`reasoning` → think channel, string tool-call args
  decoded (the loop's accumulate/finalize already handled both shapes),
  usage→stats mapping (missing → n/a, never 0), 401/404/429 mapped to the v2
  spec's error matrix. Capability probe: ~16-token streaming chat offering a
  `su1ra_probe` tool; observed fields decide tools/think caps; cached per
  model, user-overridable.
- `ollama_native.py`: wraps the existing ollama.py functions — behavior of
  the default path preserved (acceptance #1: "behave exactly as before").
- `registry.py`: get_engine(provider, base_url, api_key); per-chat overrides.
- Settings: `provider` (ollama|openai_compat) + `compat_base_url`,
  `compat_api_key` (write-only; never echoed), `compat_max_tokens`; per-chat
  `provider`/`provider_base_url` birth-stamped (NULL = follow global — same
  pattern as code_mode).
- **Naming decision of record:** the v2 spec said name the key `engine`; it
  is `provider` because `engine` was ALREADY the Ollama device selector
  (auto|cpu|gpu — store.py, engine_env(), repro-engine-switches.py). Renaming
  would have broken the DB + API + harness for zero visible gain. Documented
  as a deliberate deviation; ENGINES.md still owes the full note.

### 2. Command dispatch + provider-aware UI (task 2)
- `verb_caps()` per engine (`pull/remove/library/start/stop/unload`) exposed
  via `/api/status`; the frontend NEVER branches on provider names, it reads
  the caps — a phase-2 engine flips flags, UI follows.
- Routes dispatch: `/models/pull` (NDJSON error line), `/models/{n}` DELETE
  (400 + guidance), `unload` (not_supported payload), `/eject` (stops what
  su1ra started; "user-managed" line otherwise), `/connect` (compat → full
  probe: reachable/auth/models/latency), `/api/disk` (free: null, n/a).
- `POST /api/provider/test`: the diagnostic behind [ test connection ] and
  /connect — optional unsaved base_url/key overrides so the user can test
  BEFORE saving.
- Frontend: SettingsModal provider toggle + compat panel (base_url, LM
  Studio/llama.cpp presets, write-only key, max_tokens, test button);
  Ollama-only panels (device auto/cpu/gpu, Vulkan/iGPU, restart) render only
  under provider=ollama. ModelHub read-only when caps say so; OllamaSetup
  callout suppressed under compat. /help annotates availability.

### 3. Launch profiles (`backend/launch_profiles.py`, pulled forward from phase 2)
- Presets: **llamacpp** (find llama-server on PATH + common dirs; GGUF scan of
  ~/models · ~/Downloads · ~/.cache/llama.cpp; `-m gguf -c ctx --port`, ctx
  FIXED at launch — llama.cpp allocates KV at boot, which is WHY the picker
  exists), **lmstudio** (`lms server start`, fire-and-forget — LM Studio owns
  the process), **custom** (user profile: {name, command, cwd, url};
  `{port}` → free port; URL hint says where it will answer).
- Discipline: same as Ollama's spawned server — atexit kill-on-close,
  /eject stops them under compat, user-started servers NEVER touched,
  re-launch guard.
- Routes: GET /api/provider/launch/options (binary found, ggufs, profiles,
  running), POST /api/provider/launch (auto-saves compat_base_url when the
  active provider is openai_compat; runs in a WORKER THREAD — the probe must
  never touch the uvicorn loop; that deadlock was hit and fixed in this
  session), POST /api/provider/launch/stop.
- verb_caps.start/stop go DYNAMIC for compat (detection / has_spawned()).
- UI: empty-state `[ start llama-server ]` + `[ choose a server... ]` when a
  launchable profile exists (even under Ollama — escape hatch), settings
  panel with GGUF+ctx picker, custom-profile editor, stop button.
- User verified on real hardware: Inkling 2 Mini ~7–9 t/s through the whole
  chain.

### 4. THE RESTART BUG (user-reported, the session's best catch)
- Symptom: "whenever I restart the app, I hit start llama-server, and it
  NEVER starts… I have to get into settings, change it to localhost, then
  hit start there."
- Evidence trail (user's own log, ~/.local/share/su1ra/logs/launch-llamacpp.log):
  `listening on http://127.0.0.1:8081` then later
  `cleaning up before exit`. Root cause chain: a previous session ended
  WITHOUT clean shutdown (hard kill → atexit never ran) → its llama-server
  survived holding :8080 → next launch found 8080 busy and silently drifted
  to 8081 (the free-port picker did its job, invisibly) → the saved
  compat_base_url and the empty state still pointed at 8080 → "never starts".
  The user's manual URL workaround "worked" because a settings-side relaunch
  re-saved whichever port actually answered.
- Fixes (all regression-covered in repro-engines-launch.py):
  1. pidfiles (`launch-<profile>.pid`) + `_reclaim_stale()` — a server from
     OUR pidfile survives a hard kill? Terminate+kill it on next launch/app
     boot; port comes back. PID-recycling guarded by reading
     /proc/<pid>/cmdline for the expected binary name; foreign pids proven
     untouched in the harness.
  2. Adopt-before-spawn: if the preferred port already answers /v1/models,
     connect to it instead of spawning a competitor.
  3. URL saved UNCONDITIONALLY on spawn (we chose the port — it's known);
     the probe only grades readiness. Previously the save was gated on probe
     success, which is exactly what bit: llama.cpp answers HTTP 503 while
     the GGUF loads (minutes, cold), the old 20s probe lost that race, and
     the user had to type the URL themselves.
  4. Probe rework: reachable-but-5xx = "loading, keep waiting" (up to 120s
     for llamacpp, 45s custom); a ConnectError only gives up after a
     first-contact window (the process may not have bound yet); only a bad
     key aborts early. health() now reports 503/502 as "model loading" and
     HTTP errors separately from connect errors.
  5. Honesty: every launch line shows the ACTUAL url + model file; one-click
     remembers `launch_llamacpp_gguf` (relaunch what worked, not "first file
     in Downloads").

### 5. /term (task 3)
- Backend: POST /api/term/open (NDJSON stream; one session — re-open
  replaces, no orphan PTYs; starts in workspace.project_dir() → root →
  $HOME), /api/term/input (raw keystrokes verbatim + TIOCSWINSZ resize),
  /api/term/close. PtySession read semantics: None = idle (keep looping),
  b"" = EOF (shell gone), poll() != None = exited — the generator breaks on
  b"" and emits {exit: n}.
- Frontend: TermPane.jsx — xterm 6 + fit addon (ALREADY in package.json for
  the IDE console; zero new deps), keystrokes serialized through input
  fetches (order preserved while fetches are in flight), fit-on-resize via
  ResizeObserver, honest end states ("shell exited — /term to reopen").
  /term command toggles the pane (right-pane mode, sibling to /editor).
- **HARD RULE (structural, not by convention): the terminal is USER-ONLY.**
  No ws_* bridge, no tool path, nothing the model can enqueue or read —
  model-written code stays in the sandbox; full-privilege commands are typed
  by the human. The harness asserts TOOLS contains no term surface.
- Harness lesson: TestClient serializes per client — ALL term calls must run
  on one driver thread; a bare client.post on the never-ending open stream
  from the main thread deadlocks the harness (hit + fixed).

### 6. Casual tool tiers + run_shell (the user's scipy question)
- User's exact probe: "I ask the ai to do some math in casual mode, and it
  needs scipy… then?" — the original two-tier plan (read-only in casual)
  would have made casual math impossible or nudged /build (hostile for an
  integral). Resolution: the SANDBOX is the safety boundary, not the mode
  flag. Tiers: read/compute (read_document, request_resources, run_python,
  run_shell) armed EVERYWHERE; act (ws_*, builders) build-only.
- `run_shell` (runner.py): bash under the same discipline as run_python —
  bwrap `bash -c` on Linux; on Windows bwrap-in-WSL via `bash -s` with the
  script on STDIN (wsl_wrap grew a `tail=` param; nothing is quoted through
  wsl.exe); plain fallback with the same loud "unsandboxed" reporting. Shared
  `_execute()` core (spawn/stream/timeout/caps) extracted — run_python and
  run_shell cannot drift apart. Verified live: sandbox on, real bash output,
  run_python unregressed.
- Armed-tool gate in the chat loop: a leaky model calling ws_write in casual
  gets `[ws_write is not available in this mode… switch to build mode]` as a
  tool result, not an execution. (Placement lesson: the gate must sit BEFORE
  the dispatch chain — my first version was a dead `else` after the elif
  chain had already executed the tool. Harness caught it.)
- Casual system prompt guidance: run numbers, never guess digits; file
  artifacts → one short line pointing to build mode.

### 7. QoL batch (user asks in one message)
- /build nudge: casual asks matching NUDGE_RE get a `[ switch to /build &
  resend ]` banner above the composer — the message ALWAYS sends normally
  (never blocked), one click switches mode + re-sends into the new build
  chat. Regex deliberately silent on compute asks ("integrate x^2 with
  scipy" must NOT nudge) — test cases in the harness.
- /purge: click-to-confirm banner (`[ yes, delete everything ] / [ keep ]`),
  typed `/purge confirm` also works; clears chats only — settings, models,
  engines untouched (asserted: provider survives).
- Click-to-rename title: the top-left chat title (✎ on hover) → inline edit
  → same updateConversation path as /rename → titled_manually blocks
  auto-title.

### 8. v0.3.3 release prep
- README rewritten: "any local inference server" framing, engine-layer
  architecture diagram, Multi-engine section, Ollama-only claims diluted
  (pull/rm marked Ollama's, /eject "stops what Su1ra started", /connect
  probes on any engine), requirements lead with llama.cpp/GGUF, new command
  rows, sandbox section covers casual compute, data section notes launch
  logs. Version in README + package.json + brand-ver.
- packaging/su1ra.spec hiddenimports gained engines.* + launch_profiles +
  ollama_setup/puller/workspace/sandbox (previously missing even though
  main.py imported them — the OLD frozen installers only worked because
  PyInstaller's import graph happened to catch them transitively).
- PyInstaller was NOT installed in the venv (build script expects
  .venv/bin/pyinstaller) — installed 6.22.3.
- Linux bundle REBUILT + verified: packaging/Su1ra-linux-x64.tar.gz (260 MB),
  engine modules confirmed embedded (strings check on the exe + PYZ magic),
  v0.3.3 in the bundled JS.
- **Windows installer NOT rebuilt** — PyInstaller cannot cross-compile; must
  run `packaging\build-windows.bat` on the Windows box (WSL + Inno Setup 6).
  Told the user plainly; the spec fix means the next Windows build is safe.

## Also fixed this session (pre-session odds and ends)
- launcher-linux.sh: the venv was created when the folder was named
  `project 2` — the rename to `project 2SUTRA` left 23 files with stale
  baked-in paths, so `source .venv/bin/activate` silently fell back to
  /usr/bin/python and desktop.py died on `import uvicorn`. Repaired the venv
  in place (sed the paths back), then made the launcher RENAME-PROOF: call
  `.venv/bin/python` by explicit path (works at any path — activate scripts
  don't) and `-m pip` for installs. launcher-win.bat still owes the same fix.
- tool-loop harness stub updated for the adapter signature (fake_stream_chat
  lacked max_tokens).

## Harness inventory (all in this dir, all passing 2026-12-10)
- repro-engines-adapter.py — 36 checks: chunk contract, SSE parsing, think
  mapping, tool-arg decode, stats mapping, error matrix, probe, registry.
- repro-engines-commands.py — verb_caps shapes, dispatched routes under both
  engines, not-supported payloads, birth-pinning, provider/test.
- repro-engines-launch.py — 26 checks: options shape, profile round-trip,
  custom launch with {port}, probe riding out a 503 loader, slow-loader
  url-still-saved (the actual bug fix), verb_caps flips, /eject stops ours,
  stale-reclaim (ours killed, foreign alive, dead pid cleaned), last-gguf.
- repro-engines-term.py — no-model-surface, 404s, open→prompt→typed echo→
  marker back, reopen-replaces, resize, close.
- repro-casual-tools.py — casual tier membership, run_shell executed
  sandboxed (metadata says so), leaky ws_write refused, containment (home
  hidden; write to $HOME never lands on disk), build keeps everything,
  NUDGE_RE cases, purge-keeps-settings.
- Pre-existing: repro-engine-switches, repro-mode-prompts, repro-think-levels,
  repro-tool-loop (stub updated), repro-build-cache, repro-chat-naming,
  repro-resource-cart, repro-editor*, repro-split-thinking.

## Harness-writing lessons (cost real time here; don't repeat)
1. TestClient serializes requests per client — one driver thread for all
   calls to a streaming route, or you deadlock the harness.
2. A mock /v1 that scripts ONE tool round must special-case the capability
   probe (it POSTs /chat/completions too) or the probe eats the script.
3. Fake fixtures: argv indexes, brace counts in f-strings, str vs Path —
   three harness failures were fixture bugs, zero were product bugs. Write
   the fixture, run it standalone, THEN wire the assertions.
4. Assertion honesty: my first /etc/passwd check had the wrong threat model
   (bwrap shows a read-only /etc BY DESIGN). The real containment test is
   home-hidden + write-never-lands. Assert the property you actually mean.

## Open for next session (also in fplan.md "Next up")
- launcher-win.bat rename-proofing
- ENGINES.md (v2 spec deliverable still owed)
- Verify global stop button cancels compat streams (unverified)
- request_timeout setting
- Phase 2 remainder: anthropic-compat, per-engine extras (LM Studio runtime
  load/unload), richer launch-profile form (gpu layers, parallel slots)
- README screenshots: still 2026-10-06 era
- Windows installer rebuild on the Windows box + GitHub release upload

## HOTFIX (2026-12-10, later): Windows fresh install — backend dead on boot
- User ran a fresh install on a separate Windows box via launcher-win.bat:
  frontend built fine, then `ModuleNotFoundError: No module named 'termios'`
  from desktop.py's start_server thread → "[su1ra] backend never became
  ready". Root cause: MINE — when wiring /term I hoisted `import ptyrunner`
  to an unconditional top-level import in main.py (line 24); ptyrunner.py
  line 2 is `import pty` (POSIX-only: tty/termios under it). The repo's
  pre-existing discipline was `if os.name == "posix": import ptyrunner`
  (line 38, with HAS_PTY + a legacy non-PTY fallback in /api/run) — my
  import defeated that guard, so `from main import app` died on Windows.
- Fix: top-level import removed (posix-guard at line 38 is the only
  ptyrunner import — AST-verified); /term grew TERM_AVAILABLE = HAS_PTY and
  term_open answers `502 — interactive shell (PTY) is not available on
  Windows` instead of breaking the boot (same honest-degradation pattern
  as /api/run).
- Verified: repro script (sys.modules[pty/termios/tty] = None, i.e. the
  exact ImportError Windows raises) → `from main import app` now succeeds;
  term_open → 502 with the Windows line; full 10-harness POSIX suite ALL
  PASS (no Linux regression). Full-os.name sim is NOT feasible from Linux
  (flipping os.name breaks sysconfig/_winapi) — the scoped sim + AST check
  is the proof; final proof is the user's next Windows pull.

## HOTFIX 2 (2026-12-11): [ start llama-server ] → "TypeError: An asyncio.Future, a coroutine or an awaitable is required"
- User hit it on every llamacpp launch click after the restart-fix round.
- Root cause: MINE again — the adopt-if-answering probe I added in the
  restart fix was `_run(_probe(...))`, but `_probe` is a PLAIN function
  (it runs the async health() itself per attempt); `_run` got a dict and
  `asyncio.run(dict)` raised exactly the user's error. It fired on EVERY
  llamacpp launch (the adopt probe runs before spawn, unconditionally).
  The user's successful Inkling run predated this line; the harness missed
  it because its launch tests use the custom-profile path (probe called
  directly), never the llamacpp-only adopt line.
- Fix: `_probe(...)` called directly (launch() already runs in a worker
  thread via asyncio.to_thread — blocking is correct; `_run` is only for
  the coroutine inside _probe). Audited every _run call site: only
  `_run(eng.health())` (a real coroutine) remains.
- Verified: reproduced the EXACT error text first (lp._run(lp._probe(...))
  against a dead port), then post-fix: full llamacpp launch through the
  route end-to-end (monkeypatched _spawn, no real server) → ok + pid;
  adopt path (probe says ok) → adopted=True, spawn asserted never called;
  `grep _run(_probe` → gone. Harness grew 4 regression checks (30 PASS
  total). Lesson recorded: the harness must exercise the LLAMACPP launch
  path, not just custom profiles — the bug lived only there.

## HOTFIX 3 (2026-12-11): /think off ignored on the openai-compat path
- User: "/think off, the model still reasons?" — NOT the model. The compat
  adapter mapped only low/medium/high -> reasoning_effort; "off" mapped to
  NOTHING, so no suppression ever reached the wire and the server ran its
  default (reasoning models reason). /think off worked on Ollama native
  (think:false) and was a silent no-op on every /v1 server.
- Fix: think off/False -> chat_template_kwargs {"enable_thinking": false}
  on the wire (llama.cpp/vLLM honor it for Qwen3-family templates — Inkling
  is Qwen-based); strict servers (real OpenAI) that 400 the unknown field
  get the established stream_options treatment: pop + retry, stream still
  completes. think=None/auto stays server-default. reasoning_effort and
  the kwarg are mutually exclusive by intent.
- Verified in repro-engines-adapter.py (6 new checks): off -> kwarg on
  wire + no effort; False -> same; low -> effort, no kwarg; None ->
  neither; reject_kwargs mock -> 1 reject, retry without kwarg, stream OK.
  Model-dependence is inherent (a template that ignores enable_thinking
  can't be suppressed over the wire) — best-effort by design, same class
  of honesty as the v2 spec's "where the engine honors it".

## HOTFIX 4 (2026-12-11): the screenshot — model says "I don't have a sandbox" in casual
- User screenshot: casual chat, model denies having a python sandbox or
  document reading. Not the model lying: the CAPABILITY PROBE false-
  negatived and cached it. Old probe: bare "hi" + max_tokens 16 + expects
  a tool_calls delta. Chatty models answer in text; thinkers burn 16
  tokens on reasoning first; either way saw_tool_calls=False -> tools
  False cached FOR THE ENGINE'S LIFETIME (registry caches instances) ->
  casual route sends NO tools -> the model's denial is truthful.
- Fixes:
  1. Firm probe: system message "call the su1ra_probe tool now — do not
     reply in words" + max_tokens 64.
  2. User override: cap_overrides setting ({model: {tools/thinking/vision:
     bool|null}}) — null = probe decides. Applied BEFORE the cache check
     too (an override set after a cached probe takes effect on the next
     call — the first version read it after the cache early-return and
     never applied; harness caught it).
  3. /api/model/caps?refresh=1 busts the probe cache; response now also
     carries thinking/max_context/overridden.
  4. Console command /caps: bare = fresh probe + report; `/caps tools
     on|off` forces; `/caps tools clear` back to probe. That's the user-
     facing answer to the screenshot.
- Harness lessons (3 more): ChattyHandler needed Connection: close (parent
  sends it; without it the client idles 30s per probe — the "hang"); the
  route-level checks must sit AFTER TestClient exists; the null-override
  expectation must model what the MOCK does (it always calls the probe
  tool -> probe says True). 48 PASS in repro-engines-adapter.py.

## FEATURE (2026-12-11): web search (both modes, free-first) + OS-clock awareness
- User asks: (1) websearch setting with custom API, free default, allowed in
  casual AND build; (2) the AI always aware of current date/time from the OS.
- Search backends (setting websearch_api): **searxng DEFAULT** (keyless, any
  instance — websearch_searxng_url; public one preconfigured), **brave**
  (free 2k/mo key, websearch_brave_key — recommended upgrade), **duckduckgo**
  (keyless scrape fallback; bot-wall reported honestly, not silently empty —
  the 2026-10-13 captcha disaster avoided by design: no scraping in the
  default path). backend/websearch.py; tools web_search (5-8 results,
  title/url/snippet) + fetch_url (SSRF-guarded: loopback/RFC1918/link-local/
  metadata blocked, http(s) only, 20k text cap, HTML→text) — BOTH in the
  _EVERYWHERE tier (casual + build). Settings UI: backend dropdown +
  instance/key fields (blur-commit; key write-only like compat_api_key).
- Clock: get_datetime tool (everywhere tier; tz-aware ISO + epoch + weekday
  from the host OS clock) + a trailing context note on EVERY request (both
  modes, KV-cache pattern like ws_tail): "current date/time from the OS
  clock: <weekday, d Month Y HH:MM:SS +ZZZZ (tz)>". Model never guesses
  "today"; date MATH goes through run_python per the guidance lines.
- Harness: repro-websearch-datetime.py — 18 checks, ALL mocked (a harness
  must never touch the live web: searxng/brave/ddg URLs are module attrs,
  pinned to the loopback mock; product BRAVE_URL/DDG_URL indirection added
  for that). Cover: 3-backend parsing, key-missing/quota/bot-wall/empty
  errors, unknown-backend fallback, SSRF blocks + lifted-block read,
  tier membership, clock tz. Fixture lessons (again): asyncio.run not
  awaited in the first draft; bytes literals can't hold em-dashes; the ddg
  mock initially served JSON where the product parses HTML; fake DNS via
  socket.getaddrinfo patching is patch-order-dependent under asyncio —
  loopback-with-lifted-blocks beats resolver games.
- NOT yet exercised against real searxng/brave — first live query is the
  real test (same as the llama.cpp installer).

## HOTFIX 4 (2026-12-11): "no web search tools" / model reason-then-stops (user's UCL ask)
- User pasted the model's reasoning: it truthfully reported having only
  "thinking and run_python" (run_python was PHANTOM — from the guidance
  line) and no web search, then ended its turn after thinking with no
  answer at all. Three product defects, all mine:
  1. llama-server launched WITHOUT --jinja → llama.cpp silently drops the
     tools array → capability probe sees no tool calls → model cached
     toolless → casual armed nothing. Fix: "--jinja" in the launch cmd
     (launch_profiles.py, REQUIRED for tools + chat_template_kwargs).
  2. Casual guidance line named tools UNCONDITIONALLY ("you have
     run_python...") even when none were armed → model trusted the prompt
     over the empty tools array. Fix: the line is now generated from the
     ARMED set (per-tool clauses) + "call web_search FIRST for live info".
  3. Turn that ends after thinking with no answer and no tool calls =
     dead air. Fix: one-shot continuation nudge ([system note ... reply
     now, no more thinking]) before giving up (nudge_used flag).
- ALSO: the crash that killed the first verification run left a paren
  mismatch in the nudge block (SyntaxError — backend would not boot).
  Caught by py_compile after the session crash; fixed. LESSON: after any
  crash-interrupted edit, py_compile before trusting the tree.
- VERIFICATION STATUS: py_compile OK on main/launch_profiles/websearch;
  greps confirm --jinja, armed-set guidance, nudge flag. The TestClient
  harness run is DEFERRED — the user's Hyprland session crashed 3x around
  harness runs; coredumps show abacusai-desktop (Electron) SIGBUS FIRST
  both times (chrome_crashpad, swaync collateral), kernel log clean, and
  the crashing runs died at import (tiny process, SyntaxError) — so the
  harness is likely NOT the trigger; the AbacusAI desktop app + Xe iGPU
  driver (experimental, "bug reports may be ignored") is the suspect.
  Awaiting the user's start-hyprland TTY output + dmesg; harness runs
  resume only on a stable session.
- MACHINE: ollama COMPLETELY removed (service masked-deleted, binary,
  /usr/share/ollama models, ollama user/group, ~/.ollama, journal
  vacuumed to 200M). su1ra runs openai_compat @ 127.0.0.1:8080 only.

## SESSION CLOSE (2026-12-11 ~04:20) — state for the next session
- ALL code fixes are COMMITTED + PUSHED through c95a870. Working tree at
  close: ONE modified file, report/report/repro-engines-launch.py — the
  harness-reorder that fixes its own sequencing bug (the new TypeError
  regression checks ran while the slow-loader fake server was still in
  lp._spawned, so the running-guard rightly refused; now placed AFTER
  eject). THAT REORDERED HARNESS WAS NEVER RUN — session-crash interruption
  again. First task next session: run it, expect ALL PASS (~30 checks),
  then run the other 10 suites. Do NOT assume the fixes are wrong if it
  fails — the fixes are compile-verified; the harness reorder is what's
  untested.
- THE CRASHES: 4x Hyprland session death. Fingerprint (coredumps + the
  user's TTY photo): abacusai-desktop (Electron, the AI chat app) SIGBUS
  FIRST every time, chrome_crashpad/swaync collateral, Hyprland exits
  CODE 0 (clean — display pipeline gone), kernel log clean at crash time,
  Xe display error "DSB 8 poll error" fired at boot. NOT the harness:
  one crash happened during read-only journal checks, and the crashing
  harness runs died at import (SyntaxError, tiny process). Leading theory:
  long continuous GPU-composited streaming output in the Electron app on
  the experimental Xe KMD driver (launcher logs print "MESA: warning ...
  experimental with Xe KMD, bug reports may be ignored" every boot).
  Mitigations to try next session: `--disable-gpu` on the desktop app;
  pacman -Syu mesa/linux; report to Intel Xe tracker. The user's own plan:
  fresh AI sessions to keep context short (this log + AGENTS.md carry the
  state) — the fplan "README screenshots" item and this crash are the
  standing reminders.
- ollama: FULLY REMOVED from the machine (unit deleted, binary, models,
  user, ~/.ollama, journal vacuumed). su1ra = openai_compat @ 127.0.0.1:8080.
- Verification debt (next session, in order): 1. run reordered
  repro-engines-launch.py 2. full 11-suite pass 3. LIVE tests: real
  llama-server + Inkling via [ start llama-server ] (user manually
  confirms each fix per their plan: tools visible in casual, /think off
  honored, UCL-style ask triggers web_search, clock note present) 4. live
  searxng query 5. rebuild Linux bundle (carries --jinja fix).

# Su1ra work session — 2026-12-19 (updates, aux GGUF, engram, context labels)

Short account of the commits on top of the v0.3.3 multi-engine release:

- **`277af4c` — in-app update check.** `backend/updates.py` (`APP_VERSION` 0.3.3,
  `GET /api/update/check`, 1h cache, never raises) + dismissible App.jsx banner
  keyed on `latest@updated_at`. Harness repro-update-check.py 23/23.
- **`8c73c4a` — same-version rebuilds notify.** Installer `[Code]` writes
  `{userappdata}\su1ra\build-stamp` (epoch seconds, `ssPostInstall`); the check
  compares the release asset `updated_at` against it (`is_newer_build`, 60s skew)
  -> `newer_build` banner "newer build of this version". Rebuilt v0.3.3 installer.
- **`5d04a4c` — llama.cpp aux GGUF auto-detect + context-note rule.**
  `_gguf_kind` (model|mmproj|mtp), `detect_aux` (same-dir scan, stem-token rank),
  launch appends `--mmproj` / `--spec-type draft-mtp --spec-draft-model`;
  settings `launch_llamacpp_mmproj|mtp` (default ON); SettingsModal toggles.
  `CONTEXT_NOTE_RULE` appended in both modes; OS-clock tail build-mode only.
  Harness repro-llamacpp-aux.py (22) + repro-context-note.py (9).
- **`b5c1e4a` — context labels + max_tokens cache reset.** `server_context`
  (/props n_ctx = launch `-c`) vs `max_context` (trained window from the GGUF
  header, `gguf_context_length`); `/api/model/ctx` + `/api/model/caps` return
  both; SettingsModal "trained 128k" + "// server context: 8k"; `registry.reset_cache()`
  on compat_max_tokens PATCH (the stale 512 cap that truncated gemma).
- **`5243e79` — Qwen4 Engram lazy-load.** `engram_info` (GGUF header: arch
  `qwen4*` or `per_layer_token_embd` tensor -> `{detected, arch, table_gib}`);
  launch appends `--load-mode mmap --lazy-mode on` when detected and
  `launch_llamacpp_engram` (default ON) is on; SettingsModal toggle
  "engram — <arch> · ~<n> GiB (stream from disk)".
- **`953a51f` — installer rebuilt** with the engram code (still v0.3.3, SHA256
  `8cda5123…`), not uploaded to the GitHub release yet.
- **`92bd29d` / `428979e` — docs** (AGENTS.md, report/AGENTS.md, fplan.md).
- Open: live UI click-through of the new toggles/labels; real llama-server launch
  with aux/engram flags (Qwen4 GGUF download pending); per-engine feature toggles
  + first-class Unsloth / LM Studio profiles (fplan, not started).

# Su1ra work session — 2026-12-20/21 (file browser, build-mode tools, startup flags, MoE offload)

Commits on top of the 2026-12-19 session:

- **`2ddc032` — model file browser.** `GgufBrowser.jsx` (`[ browse ]` in the
  llama.cpp launcher in SettingsModal + EngineIntro) lists every drive root,
  navigates folders, shows `.gguf` files with size/kind, recursive search
  (`root` + query). Backend `launch_profiles.browse_dir()`, `search_ggufs()`
  (skips hidden/system dirs, cap 200), `gguf_info(path)`; routes
  `GET /api/provider/gguf/browse|search|info`. `detect_aux` now scans the
  model's OWN directory. Harness `repro-gguf-browser.py` ALL PASS.
- **`5ac5997` — launch() path validation.** A folder path or non-.gguf file
  given as `gguf` returns a clear error instead of falling back to a scanned
  model (a folder handed to llama-server `-m` fails as "Permission denied").
- **`b05faf6` — build mode always offers tools.** The capability probe is a
  heuristic (a chatty model answering the probe in text was marked toolless,
  so build mode sent no `tools` array and the model replied "I cannot execute
  operating system commands"). Build mode (`body.code_mode`) now always sends
  the full toolset; the probe only gates casual mode's read+compute tier.
  `ollama_native` honors `/caps tools on|off` overrides too.
  `repro-tool-loop.py` ALL 10 tool cases pass.
- **`ae1b172` — startup flags box per engine.** `launch_flags_ollama|llamacpp|
  lmstudio` settings (debounced autosave, survive restart); SettingsModal
  `FlagsBox` with clickable default chips (hover = description); `_flag_args`
  appends to the llama-server command, Ollama turns `KEY=VALUE` into env,
  LM Studio appends to `lms server start`. `_shsplit` is `shlex.split`
  (quote-aware — `-ot "regex"` survives as one arg).
- **`e840b25` → `3398d93` → chip cleanup — MoE offload chip corrected.** First
  chip was a 3-tier `-ot "...=CPU"` + `-ot "...=NONE"` split; the user's
  llama-server (build 13411) rejected it: `-ot` twice is DEPRECATED (only last
  value used) and `NONE` is not a buffer type — only `CPU` and `Vulkan0`
  exist. Replaced with `-ngl 99 --n-cpu-moe 20 -fa on`; `--cpu-moe` relabelled.
  **Then cleaned up (2026-12-21): the user's 5 t/s was a CUDA/system problem,
  not the app — the flags box was working. The chip list is now just the four
  basics: `-ngl 99`, `--cpu-moe`, `-fa on`, `--cache-type-k q8_0 --cache-type-v
  q8_0`; the big `-ngl 99 --n-cpu-moe 20 -fa on` chip and the `-ngl 20` /
  `--n-cpu-moe 20` / `--no-kv-offload` / `--flash-attn on` / `--mlock` / `-t 8`
  chips are gone. Lesson kept: `--cpu-moe` keeps ALL experts on CPU (GPU runs
  dense layers only); `--n-cpu-moe N` is the partial split; no SSD/NONE tier in
  this build — only Engram streams from disk (`--lazy-mode on`). The LAN-server
  command that works: `-ngl 99 --cpu-moe -fa on --cache-type-k q8_0
  --cache-type-v q8_0`.**
- **Installer rebuilds** (all v0.3.3, not uploaded to the GitHub release):
  `141efbc` file browser, `d9ce36d` launch() validation, `c8eebeb` build-mode
  tools, `d78ab08` flags box, `e840b25` 3-tier chip, `3398d93` corrected chip
  (SHA256 `9e455c50...`, 30,778,398 bytes, built 19:23:35), `d57d2b6` chip
  cleanup, `82f7c64` with Extensions manager Phase 0 (SHA256 `1212115d...`,
  30,785,997 bytes, built 2026-12-28 19:10), `65a7104` diffusion Phase 0
  (SHA256 `555131b2...`, 30,828,965 bytes, built 2026-12-28 21:29).
- **`66bceb9` — AGENTS.md** file browser + launch() validation notes.
- Open: installer not run; browser UI / flags box / chips not click-verified in
  the app; `-ot`/`NONE` finding not yet in AGENTS.md (this commit); per-engine
  feature toggles + first-class Unsloth / LM Studio profiles still fplan-only;
  Qwen4 Engram sidecar file (`.gguf_file`) not detected — only in-header
  `per_layer_token_embd` / `qwen4*` arch is checked.


# Su1ra work session — 2026-12-28 (Extensions manager Phase 0 — built-ins)

Uncommitted working-tree changes (user asked to leave them uncommitted).

- **`backend/tool_registry.py` (new)** — the built-in tool registry table
  (`TOOL_REGISTRY`: id, kind tool|rail, tier everywhere|build|rail, modes,
  can_disable, description) for all 17 tools + 5 safety rails
  (workspace_boundary, no_delete_rule, tier_gate, ssrf_guard, sandbox_default —
  `can_disable=False`). Helpers: `everywhere_ids()` (the ONE tier table —
  `main._EVERYWHERE` now derives from it), `disabled_list()`, `disabled_set()`,
  `set_disabled()` (validates; unknown ids / rails / non-lists → ValueError),
  `filter_tools()`, `armed_tools(code_mode, TOOLS, EVERYWHERE_TOOLS)`,
  `public()`. Setting key `disabled_tools` = JSON array of tool ids; empty =
  today's behavior exactly. `TOOLS` / `EVERYWHERE_TOOLS` / `_TOOL_NAMES` shapes
  in main.py unchanged.
- **`backend/main.py`** — `SettingsUpdate.disabled_tools: list | None`; GET
  `/api/settings` returns `disabled_tools`; PATCH validates via
  `tool_registry.set_disabled` (422 on unknown/rail/non-list); new
  `GET /api/extensions/builtins` → `{builtins: [...with disabled flag],
  disabled: [...]}`. Chat handler arms
  `tool_registry.armed_tools(body.code_mode, TOOLS, EVERYWHERE_TOOLS) or None`.
  Prompt guidance derives from the SAME armed set in BOTH modes: casual
  guidance names only armed compute/web/doc/datetime tools and drops the
  "call web_search FIRST" / "RUN IT" lines when those tools are off; the build
  directive emits FILE-FIRST only with ws_write, ws_rules sentences per armed
  ws_* tool, REFERENCE DISCIPLINE only with request_resources, builder
  paragraph only for armed builders, listing_note / listing tail / no-active-
  project note / clock-tail hints all conditional. With nothing disabled the
  text is unchanged. Tier gate: a disabled tool called anyway gets
  `[<name> is disabled (Extensions → Built-ins)…]` and is NOT executed; the
  casual mode refusal for build-only tools is unchanged. Unknown-tool fallback
  lists the armed names.
- **`frontend/src/components/ExtensionsModal.jsx` (new)** — modal with four
  tabs: built-ins (live), tools / mcp / skills (placeholders for Phases 1-3).
  Built-ins fetches `/api/extensions/builtins`, groups tools by tier
  (casual+build read/compute, build-only workspace+builders) with a checkbox
  per tool (immediate PATCH `disabled_tools` via App's `saveSettings`, optimistic
  + revert on error, `// autosaved` state), plus the locked "always on —
  safety rails" list. Escape / backdrop closes.
- **`frontend/src/App.jsx`** — imports ExtensionsModal; `/ext` command (COMMANDS
  + handler, boot-gated like `/settings`); `extensionsOpen` state; `saveSettings`
  accepts `disabledTools` → `disabled_tools`; SettingsModal gets
  `onOpenExtensions`; ExtensionsModal rendered with `onSave={saveSettings}`.
- **`frontend/src/components/SettingsModal.jsx`** — `[ extensions ]` button in
  the header (closes Settings, opens Extensions).
- **`frontend/src/index.css`** — `.modal-ext`, `.ext-tabs/.ext-tab`,
  `.ext-section`, `.ext-row` (+ `.off`/`.locked`), `.ext-body/.ext-name/
  .ext-tier/.ext-desc/.ext-lock`; `.modal .ext-row input[type="checkbox"]`
  override for the `.modal input { width: 100% }` gotcha.
- **`report/report/repro-extensions-builtins.py` (new)** — 46 checks, ALL PASS:
  registry integrity (covers TOOLS, tier table == EVERYWHERE_TOOLS, rails
  locked, descriptions), settings round-trip + 422s (unknown, rail, non-list),
  chat filter + guidance in casual and build (disabled tools not offered and
  not named; remaining tools still named; FILE-FIRST dropped with ws_write;
  REFERENCE DISCIPLINE dropped with request_resources; clock tail drops
  get_datetime), tier gate refusal (disabled web_search / build_pptx not
  executed; ws_write in casual still mode-refused), builtins endpoint flags.
- **Verification run (2026-12-28):**
  - `repro-extensions-builtins.py` — ALL CHECKS PASSED (46).
  - `repro-tool-loop.py` — ALL 10 tool cases completed the loop.
  - `repro-context-note.py` — ALL PASS.
  - `repro-engines-adapter.py`, `repro-engines-commands.py` — ALL PASS.
  - `repro-casual-tools.py` — 2 pre-existing FAILs (`sandbox actually on` /
    `sandbox metadata reports mode`: Windows reports `wsl`, harness expects
    `on`; containment checks pass).
  - `repro-mode-prompts.py` — 4 pre-existing FAILs (casual now always carries
    CONTEXT_NOTE_RULE; harness asserts exact equality).
  - `repro-resource-cart.py` — pre-existing harness error (stub lacks
    `max_tokens` kwarg).
  - `cd frontend && npm run build` — OK (dist rebuilt).
- **NOT verified:** live click-through of the Extensions modal — the browser
  tool's auto-mode gate refused the click/press/execute calls (3 in a row) on
  the local test server (:8011; :8000 was already held by the user's running
  app, untouched). Backend API + build are verified; the modal's visual render
  is not.
- **Layout fixes (2026-12-28, after a click-through on a headless Edge via CDP
  at 1280x820 and 760x560):**
  - `ExtensionsModal.jsx` — header + `.ext-tabs` wrapped in `.ext-sticky`;
    body wrapped in `.ext-content`. `index.css` — `.modal-ext { padding: 0 }`,
    `.ext-sticky { position: sticky; top: 0; z-index: 2; background:
    var(--surface); padding: 20px 22px 0 }`, `.ext-content { padding: 0 22px
    20px }`. (A negative-margin sticky inside `.modal`'s padding pins 20px low
    — the sticky element is clamped to its containing block's content box —
    and leaves a 20px strip where the list shows through; dropping the modal's
    padding fixes both.) Verified: at both viewports the bar stays at modal
    top+1, spans the full scrollport width, and covers the scrolled list.
  - Toggle confirmation `{msg}` moved from the bottom of the built-ins tab to
    directly under the intro note (`.ext-msg`, accent color); same text and
    save behavior.
  - `SettingsModal.jsx` header: `flex-wrap: wrap` + `gap: 8` on the header row
    and the right-hand group, `white-space: nowrap` on `// autosaved` — at
    420px the buttons drop to a second row cleanly, no overlap/overflow.
  - Re-verified: checkboxes 13x13, tabs switch, Escape/backdrop close, no
    horizontal overflow, no JS exceptions/console errors. Leftover :8011 test
    backend and temp APPDATA folders removed; :8000 untouched.
- **Left for later phases:** custom tools (Phase 1), MCP client (Phase 2),
  skills packs + `/skill` (Phase 3), import/export + per-chat scoping +
  approval prompts (Phase 4); non-tool feature toggles (auto-context listing
  note, auto-title, sysmon, /web pane, editor pane, update check) not added.
  Windows installer rebuilt 2026-12-28 with the Extensions manager (Phase 0) —
  see "Installer rebuilds".


# Su1ra work session — 2026-12-28 (sub-agent design Phase A — agent_loop extraction)

Uncommitted working-tree changes (user asked to leave them uncommitted; no
`call_subagent` yet — that is Phase B).

- **`backend/agent_loop.py` (new)** — the tool dispatch chain + tool round loop
  extracted from the `/api/chat` handler, pure refactor (parent behavior
  byte-identical). API:
  - `ToolContext` dataclass: `conversation_id, model, engine, sys_prompt,
    temperature, context_length, think, tools, armed, tool_names, code_mode`.
    `tool_names` = all known tool names (the tier-gate disabled check + the
    content-call heal); `armed` = the mode's tier minus disabled.
  - `execute_tool(name, arguments, ctx) -> ToolOutcome(result, result_text,
    ws_path, code)` — tier gate (mode refusal / disabled refusal) + the whole
    if/elif dispatch chain (run_python, run_shell, web_search, fetch_url,
    get_datetime, ws_ls/read/write/edit/mkdir/cd, build_pptx, build_xlsx/docx/
    pdf, read_document, request_resources, unknown-tool fallback). No events,
    no DB writes — the loop owns those.
  - `run_tool_loop(ctx, working)` — async generator yielding the same event
    dicts the handler used to json.dumps (stream chunks, `{"tool_start"}`,
    `{"tool"}`, `{"done"}`); owns the round cap (`MAX_TOOL_ROUNDS`), the
    "budget used up" note, the empty-after-thinking nudge, content-call heal,
    `save()` (assistant row + `tool_calls`), tool rows, `working` mutation.
  - Moved helpers/constants (re-exported by main): `format_ws_result`,
    `format_pptx_result`, `format_doc_result`, `read_document_slice`,
    `clean_resource_items`, `format_resource_request`, `accumulate_tool_calls`,
    `finalize_tool_call`, `detect_content_tool_call(text, tool_names)`,
    `tool_result_text`, `MAX_TOOL_ROUNDS`, `MAX_RESULT_CHARS`,
    `INLINE_DOC_CHARS`, `RAW_FETCH_CHARS`, `SUMMARIZE_INPUT_CHARS`.
- **`backend/main.py`** — the chat handler's `generator()` is now
  `async for event in agent_loop.run_tool_loop(ctx, working): yield
  json.dumps(event) + "\n"` with `finally: await loop.aclose()` (client
  disconnect still runs the loop's `finally: save()` — verified). Kept
  `main.detect_content_tool_call(text)` as a wrapper over
  `agent_loop.detect_content_tool_call(text, _TOOL_NAMES)` (harness calls it).
  Removed the moved helper definitions + the duplicate `INLINE_DOC_CHARS`
  definition; `import websearch`/`pptx_builder` kept (harnesses touch
  `main.websearch`).
- **`report/report/repro-agent-loop.py` (new)** — 14 checks, ALL PASS:
  `execute_tool` direct (ws_ls, read_document, tier gate, disabled refusal,
  unknown-tool fallback, request_resources), `run_tool_loop` direct (event
  order tool_start→tool→delta→done, working list, DB rows), and the parent
  `/api/chat` event sequence == the direct loop's (ids stripped).
- **Verification:** `py_compile` + `import main, agent_loop` OK. Harnesses vs
  the 2026-12-28 baseline: repro-tool-loop ALL 10 cases; repro-agent-loop ALL
  PASS; repro-extensions-builtins ALL PASS; repro-context-note ALL PASS;
  repro-chat-naming ALL PASS; repro-casual-tools same 2 pre-existing FAILs
  (sandbox label `wsl` vs `on`); repro-mode-prompts same 4 pre-existing FAILs;
  repro-resource-cart same pre-existing harness error (`max_tokens` kwarg);
  repro-engines-adapter/commands, repro-think-levels, repro-engine-switches,
  repro-update-check ALL PASS. Also diffed the full NDJSON event stream + DB
  messages (roles/content/tool_calls/stats, ids normalized) against a HEAD
  worktree across 23 scripted scenarios (tool calls, multi-tool round, ws_*,
  builders + code recovery, failures, content heal, budget exhausted, nudge,
  error chunk, disabled tool, real doc read, run_python exception): IDENTICAL
  (293 lines each).
- **Not done (Phase B+):** `call_subagent` tool, sub-agent prompt/context
  isolation, frontend rendering of sub-agent events.


---

# Su1ra work session — 2026-12-28 (sub-agent design Phase B — call_subagent)

Uncommitted working-tree changes (user asked to leave them uncommitted). Phase B
adds the `call_subagent` tool on top of Phase A's `agent_loop.run_tool_loop`.

- **`backend/agent_loop.py`** — `ToolContext` gains `persist=True`,
  `max_rounds=MAX_TOOL_ROUNDS`, `depth=0`; `run_tool_loop` uses `ctx.max_rounds`
  and skips the assistant/tool DB writes when `ctx.persist` is False.
  `run_subagent(arguments, ctx, result_box)` = async generator driving a NESTED
  `run_tool_loop` on a fresh `working` list (`Task: …` + optional `Context:`),
  parent model, focused system prompt (+ Workspace ROOT/PROJECT when ws tools are
  armed), think=False default, `persist=False`, `max_rounds` 3 default / 5 hard
  cap, `timeout_s` 120 default / 300 cap (queue + driver task + deadline; timeout
  cancels the nested loop). Tool subset = parent `armed` ∩ mode set −
  `{call_subagent, ws_cd, request_resources}` − `disabled_tools`; `mode:"read"`
  default = ws_ls/ws_read/read_document/web_search/fetch_url/run_python/
  run_shell/get_datetime; `mode:"build"` (build parent only, else refused) adds
  ws_write/ws_edit/ws_mkdir/build_*. Depth guard (`depth>=1` refused) on top of
  the subset exclusion. `_CountingEngine` proxy counts rounds (one stream_chat
  call = one round); `_subagent_tool_summary` builds the compact trace entries;
  `_format_subagent_result` builds `[subagent · model · N rounds · M tool
  calls]` + answer + `[trace: …]`, capped at 8000 chars (answer trimmed first,
  trace cap 1200). `execute_tool` has a `call_subagent` branch (drains the
  generator for direct callers); `run_tool_loop` drives the generator itself
  when `call_subagent` is armed so the `subagent_start` / `subagent_tool` /
  `subagent_done` events stream live — the sub-agent's own chunks are consumed
  and never leak into the parent stream. `model` arg accepted but ignored
  (Phase B = same model only).
- **`backend/main.py`** — `call_subagent` tool definition in `TOOLS` (task
  required; model/mode/context/max_rounds/timeout_s/think optional) — everywhere
  tier so it lands in `EVERYWHERE_TOOLS` automatically; casual guidance +
  build directive mention it when armed.
- **`backend/tool_registry.py`** — `call_subagent` row (everywhere,
  casual+build, can_disable True).
- **`frontend/src/components/ChatView.jsx` + `index.css`** — `SubagentBlock`:
  a collapsible card for tool rows starting with `[subagent · ` (header label,
  timeout/error notes, answer, trace). api.js already ignores unknown NDJSON
  keys, so the subagent_* events don't break the stream.
- **`report/report/repro-subagent.py` (new)** — 76 checks, ALL PASS:
  registration/schema; nested loop (fresh working list, parent model, system
  prompt, think off, 4 engine calls); event order + payloads; no delta leak;
  result format/header/trace; DB isolation (3 rows, no sub-agent transcript);
  read/build/casual subsets; disabled_tools; model arg ignored; context/think
  args; recursion (no call_subagent in subset, tier-gate refusal, depth guard);
  max_rounds 2 + hard cap 5 + budget round without tools; timeout (1.07s vs 5s
  sleep, status=timeout, exit 1); 8000-char output cap; cancel (0.03s close, no
  leftover tasks, no sub-agent rows); /api/chat NDJSON in build + casual.
- **Verification:** `py_compile` + `import main, agent_loop` OK; `npm run build`
  OK; harness suite vs the 2026-12-28 baseline: repro-agent-loop ALL PASS (14),
  repro-extensions-builtins ALL PASS (47), repro-context-note ALL PASS (9),
  repro-engines-adapter ALL PASS (60), repro-engine-switches ALL PASS (12),
  repro-think-levels ALL PASS (58), repro-chat-naming ALL PASS (17),
  repro-update-check ALL PASS (37), repro-tool-loop ALL 10 cases,
  repro-engines-commands ALL PASS on re-run (first run hit a Windows
  ConnectionResetError flake), repro-casual-tools same 2 pre-existing FAILs
  (sandbox label wsl vs on), repro-mode-prompts same 4 pre-existing FAILs
  (CONTEXT_NOTE_RULE), repro-resource-cart same pre-existing harness error
  (max_tokens kwarg). SubagentBlock parsing checked in node against 3 real
  output shapes.
- **Not done (Phase C/D):** subagent_model / subagent_base_url settings + the
  per-call model override (Phase C); profiles, streaming card, background tasks
  (Phase D). Installer NOT rebuilt; nothing committed.

## 2026-12-28 — sub-agent Phase C (subagent_model / subagent_think / subagent_base_url)

Uncommitted working-tree changes on top of Phase A + B (user asked to leave them
uncommitted).

- **`backend/agent_loop.py`** — new resolution helpers:
  `resolve_subagent_model(arguments, ctx)` (per-call `model` arg > `subagent_model`
  setting > parent model; stripped, 200-char cap), `resolve_subagent_think(arguments)`
  (per-call `think` arg > `subagent_think` setting > false; canonicalized via
  `store.normalize_think` → `ollama.normalize_think_param`, invalid values degrade
  to False), `resolve_subagent_engine(ctx)` (`subagent_base_url` set →
  `engine_registry.get_engine(provider="openai_compat", base_url=..., api_key=
  compat_api_key)`; empty → parent's `ctx.engine`). `run_subagent` uses all three:
  the nested loop runs on the resolved engine/model/think, `subagent_start` carries
  the resolved model, and the result header shows the resolved model. Multiple
  call_subagent calls in one round still run SEQUENTIALLY (distinct-engine
  concurrency deferred to Phase D).
- **`backend/main.py`** — `SettingsUpdate` gains `subagent_model` /
  `subagent_think` / `subagent_base_url`; GET /api/settings returns them (default
  ""); PATCH validates (model strip + 200 cap; think via store.normalize_think,
  422 on invalid; base_url http(s) or empty, 500 cap); "nothing to update" guard
  updated. `call_subagent` schema descriptions updated (`model` now honored,
  `think` defaults to the setting).
- **`frontend/src/App.jsx`** — `subagent` state `{model, think, baseUrl}` seeded
  from GET /api/settings; `saveSettings` accepts `subagentModel` / `subagentThink`
  / `subagentBaseUrl` and PATCHes `subagent_model` / `subagent_think` /
  `subagent_base_url` (base URL skipped mid-typing unless empty or http(s));
  props passed to SettingsModal.
- **`frontend/src/components/SettingsModal.jsx`** — "Sub-agents — call_subagent"
  section under the loadout grid: model text input + installed-model picker
  (commitNow), ThinkLadder (commitNow), base URL input (debounced autosave),
  resolution note.
- **`report/report/repro-subagent.py`** — Phase C checks: per-call model arg
  overrides parent + setting; `subagent_model` setting used when no arg; header
  shows the resolved model; `subagent_think` setting / per-call override / ultra
  alias / invalid degrade; empty base_url → parent engine; base_url builds an
  OpenAICompat engine; monkeypatched `get_engine` asserts provider/base_url/
  compat_api_key and that the sub-agent is routed to the remote engine while the
  parent stays on its own; /api/settings GET/PATCH round-trip + 422 validation +
  200-char cap + clear.
- **Verification:** `py_compile` + `import main, agent_loop` OK; `repro-subagent.py`
  ALL CHECKS PASSED (Phase B + Phase C checks); `cd frontend && npm run build` OK
  (built in 6.02s). Harness suite vs the 2026-12-28 baseline: repro-agent-loop,
  repro-extensions-builtins, repro-context-note, repro-engines-adapter (exit 0;
  logged ConnectionResetError warnings only), repro-engine-switches,
  repro-think-levels, repro-chat-naming, repro-update-check, repro-tool-loop,
  repro-engines-commands (exit 0; logged ConnectionResetError warning) all pass;
  repro-casual-tools same 2 pre-existing FAILs (sandbox label wsl vs on);
  repro-mode-prompts same 4 pre-existing FAILs (CONTEXT_NOTE_RULE);
  repro-resource-cart same pre-existing harness error (max_tokens kwarg).
  Installer NOT rebuilt; nothing committed.

## 2026-12-28 — sub-agent Phase D (named sub-agent profiles)

- **`backend/agent_loop.py`** — `subagent_profiles` setting (JSON list of
  `{label, model, base_url, think, description}`): `clean_subagent_profiles`
  (max 20; label required/stripped/40 cap/unique case-insensitive; model 200
  cap; base_url http(s) or empty; think canonical via store.normalize_think or
  empty; description 200 cap; raises ValueError → PATCH 422),
  `load_subagent_profiles()` (junk degrades to []), `resolve_subagent_profile`
  (label lookup case-insensitive; unknown label raises ValueError listing
  available labels), `subagent_profiles_text()` (one line per profile for the
  orchestrator), `inject_subagent_profiles(tools)` (copy of the request tool
  list with the profile listing appended to the call_subagent description —
  TOOLS never mutated). Resolution helpers now profile-aware:
  `resolve_subagent_model(arguments, ctx, profile)` (per-call model > profile
  model > subagent_model setting > parent), `resolve_subagent_think(arguments,
  profile)` (per-call think > profile think > subagent_think setting > false),
  `resolve_subagent_engine(ctx, profile)` (profile base_url >
  subagent_base_url setting > parent engine; non-empty base_url →
  engine_registry.get_engine(provider="openai_compat", base_url=..., api_key=
  compat_api_key)). `run_subagent` resolves the profile from the `profile`
  arg (unknown label → rejected tool result with the available labels),
  `subagent_start` carries `profile`, result header is
  `[subagent · <label> · <model> · N rounds · M tool calls]` when a profile
  ran (else `[subagent · <model> · ...]`).
- **`backend/main.py`** — `SettingsUpdate.subagent_profiles`; GET /api/settings
  returns `subagent_profiles`; PATCH validates via clean_subagent_profiles
  (422) and stores JSON; "nothing to update" guard updated. `call_subagent`
  schema gains `profile` (optional string) + description mentions profiles;
  request-time tool list goes through `agent_loop.inject_subagent_profiles`;
  build directive subagent_note appends the profile listing when profiles
  exist.
- **`frontend/src/App.jsx`** — `subagent.profiles` state seeded from
  GET /api/settings; `saveSettings` accepts `subagentProfiles` and PATCHes
  `subagent_profiles`; passed to SettingsModal as `subagentProfiles`.
- **`frontend/src/components/SettingsModal.jsx`** — "Sub-agent profiles"
  section below the sub-agent chooser: `[ + add sub-agent profile ]` button
  (disabled at 20) adds a row with label, description, server select (parent
  engine / Ollama current URL / launch profile with URL / custom URL + input),
  model text input + installed-model picker, ThinkLadder, `[ remove ]`.
  Text inputs ride the debounced autosave; selects/think/add/remove use
  commitNow.
- **`report/report/repro-subagent.py`** — schema properties include `profile`;
  Phase D checks: GET default [], PATCH 422s (empty label, duplicate
  case-insensitive, bad base_url, bad think, >20, non-list), round-trip +
  caps, case-insensitive lookup, unknown label error, inject_subagent_profiles
  enumeration + TOOLS not mutated, resolution order (profile model/think,
  per-call model/think overrides, empty profile fields fall back to settings),
  unknown profile refused, profile base_url routes to OpenAICompat engine
  (monkeypatched get_engine), subagent_start profile, header label, /api/chat
  wire description enumerates profiles, clear.
- **Verification:** `py_compile` + `import main, agent_loop` OK;
  `repro-subagent.py` ALL CHECKS PASSED; `cd frontend && npm run build` OK
  (5.86s). Harness suite results appended below.
  Suite (isolated XDG_DATA_HOME/APPDATA per script): repro-agent-loop 14 PASS,
  repro-extensions-builtins 47 PASS, repro-tool-loop 10/10, repro-think-levels
  58 PASS, repro-update-check 37 PASS, repro-chat-naming 17 PASS,
  repro-context-note 9 PASS, repro-editor 11 PASS, repro-engine-switches 12 PASS,
  repro-engines-adapter 60 PASS, repro-engines-commands 25 PASS,
  repro-llamacpp-aux 34 PASS, repro-gguf-browser 23 PASS, repro-subagent ALL
  CHECKS PASSED. Same pre-existing failures as baseline: repro-casual-tools 2
  FAILs (sandbox label), repro-mode-prompts 4 FAILs (CONTEXT_NOTE_RULE),
  repro-resource-cart harness error (max_tokens kwarg). Also observed on this
  box, unrelated to Phase D (no files in those paths changed):
  repro-engine-install PosixPath error, repro-editor2 FileNotFoundError,
  repro-engines-term 4 FAILs (PTY), repro-engines-launch restarts the shell.
  Installer NOT rebuilt; nothing committed.

### 2026-12-28 — Sub-agent profiles UI click-through (Phase D follow-up)

- Drove SettingsModal's Sub-agent profiles section in headless Edge (CDP,
  1280x820 / 760x560 / 420x800) against a test backend on :8011 with a temp
  APPDATA (user's :8000 untouched). Layout clean at all three widths: modal
  overflowX 0, no element crossing the modal bounds, label input + [ remove ]
  row fits, ThinkLadder wraps at 420, add button disables at 20 rows.
- **Bug found + fixed:** `[ + add sub-agent profile ]` (and the debounced
  autosave effect) PATCHed a freshly added profile with `label: ""`, which
  `agent_loop.clean_subagent_profiles` rejects → 422 and "// save failed —
  retrying" in the modal footer (also on remove while another draft was
  unlabeled). `SettingsModal.jsx` now filters out label-less drafts via
  `validSubProfiles()` before every `subagentProfiles` commit (commitNow and
  buildPayload). Re-verified: 0 422s, all PATCH 200, round-trip
  label/description/server(custom URL)/model/think persisted, save state
  `// autosaved`, no JS errors. Frontend rebuilt.
- **Repro check added (2026-12-28):** `report/report/repro-subagent.py`
  section 12 covers the empty-label draft filter — PATCH rejects a label-less
  draft mixed with a valid profile / whitespace-only / missing label (422) and
  leaves stored profiles unchanged, the filtered valid-only list passes,
  `SettingsModal.jsx`'s `validSubProfiles` guards all 4 `subagentProfiles`
  commit sites, the built bundle carries the same filter at all 4 sites, and a
  node eval of the minified filter drops label-less/whitespace drafts while
  keeping valid rows. 138 PASS, ALL CHECKS PASSED; repro-extensions-builtins
  and repro-agent-loop still ALL CHECKS PASSED.

### 2026-12-28 — Diffusion server integration Phase 0 (diffusion_profiles + openai_images)

- **Built (working tree, uncommitted):** `backend/diffusion.py` (profile
  validation/load/resolve/text/inject + `openai_images` adapter: POST
  `{base_url}/images/generations`, `n=1`, `response_format=b64_json` → bytes,
  180s timeout, 20 MB cap, size 64–2048, steps 1–100, cfg 0–30, prompt 4000
  chars, PNG/JPEG/WEBP/GIF/BMP sniff + PNG dims; `a1111`/`comfy` raise a
  clear "only 'openai_images' is implemented" error). Setting
  `diffusion_profiles` (SettingsUpdate + GET/PATCH /api/settings, 422s on
  non-list/>20/missing label/duplicate label/bad kind/non-http base_url).
  `generate_image` tool (registry row everywhere + can_disable, TOOLS schema,
  `agent_loop._generate_image` branch, `inject_diffusion_profiles` in the chat
  handler, casual guidance + build directive image note; Phase 1 args
  reference/strength/mask/save_to rejected clearly). Result saved via
  `main._store_attachment` → DATA_DIR/attachments (kind=image, filename
  `generated-<n><ext>`), linked to the tool row in `run_tool_loop` so
  `[image N]` is the real conversation idx; result text `[image ok] …` +
  markdown link, never base64. Frontend: ChatView `ImageBlock` (thumbnail +
  `[ open ]`/`[ download ]`), react-markdown `img` override → `ChatImage`
  (click opens the artifact pane via a tiny html doc), SettingsModal
  "Diffusion profiles — generate_image" section (validDiffProfiles draft
  filter), App.jsx `diffusion.profiles` state + payload, index.css styles.
  Frontend rebuilt (`dist/assets/index-AXXJxrBd.js`).
- **Harness:** `report/report/repro-diffusion.py` — 94 PASS, ALL CHECKS PASSED
  (registry/schema, profile 422s + caps + round-trip, inject/resolve, adapter
  against a local stub HTTP server incl. 500/non-JSON/url/non-image/oversize/
  timeout/unreachable, execute_tool e2e + clamps + Phase 1 rejections,
  run_tool_loop two-image numbering + attachment linking, /api/chat wire
  guidance + disabled tool, frontend source + built-bundle checks).
- **Regressions:** repro-extensions-builtins 47 PASS, repro-subagent 138 PASS,
  repro-agent-loop 14 PASS, repro-tool-loop ALL 10 CASES, repro-context-note
  9 PASS — all ALL CHECKS PASSED. Same pre-existing failures as baseline:
  repro-casual-tools 2 FAILs (sandbox label), repro-mode-prompts 4 FAILs
  (casual system prompt).
- **UI check (headless browser, temp APPDATA backend on :8011):** opened a
  seeded chat — ImageBlock rendered (header + 320x240 thumbnail + [ open ] /
  [ download ]), inline markdown image rendered via ChatImage, `[ open ]`
  opened the artifact pane with the image; SettingsModal showed the Diffusion
  profiles section with the seeded profile, `[ + add diffusion profile ]`
  added a draft without a 422 (`// autosaved`), typing a label persisted it
  (debounced), kind select committed immediately (a1111), `[ remove ]`
  removed it.
- **Not verified:** no real diffusion server was contacted (stub HTTP server
  only). Phase 1 (a1111 adapter, reference/strength/mask, workspace
  write_bytes + save_to, /api/workspace/raw + preview base-href, build-mode
  auto-save to assets/, build_pptx image use) and Phases 2-3 not started.

### 2026-12-28 — startup EngineIntro: diffusion (image/video) engine cards

- **EngineIntro.jsx:** new full-view-only (`!compact`) `image & video engines`
  section under the chat engine cards — 3 cards mirroring the chat card
  styling (`DIFFUSION_ENGINES`): OpenAI-compatible images (`lightest`,
  image-only, works today, default label `Local images`, `:8080/v1`),
  AUTOMATIC1111 / Forge (`classic local SD`, image-only, adapter Phase 1,
  `Local SD`, `:7860`), ComfyUI (`images + video`, node-graph workflows,
  heavier, adapter Phase 2, `ComfyUI`, `:8188`). Clicking a card opens an
  inline mini-form (label, base_url, model) prefilled from the card;
  `[ add profile ]` saves a diffusion profile through
  `onAddDiffusionProfile` (App.jsx `addDiffusionProfile` → `saveSettings({
  diffusionProfiles: [...existing, profile]})` → PATCH `/api/settings`; a 422
  throws and the card shows the message). Client-side checks: label required,
  http(s) base_url, duplicate label case-insensitive → inline error. After
  saving, the panel confirms (openai_images: "generate_image can use it now";
  a1111/comfy: "saved; the <kind> adapter lands in Phase 1/2") and a
  `// configured: Label (kind) · ...` line lists the saved profiles. Props
  flow App.jsx → ChatView → EngineIntro (`diffusionProfiles`,
  `onAddDiffusionProfile`). CSS: `.engine-diffusion` dashed top rule. The
  compact SettingsModal copy hides the section (SettingsModal already has the
  full Diffusion profiles editor, and its local diffProfiles state would go
  stale against a PATCH from the cards).
- **Verification:** `npm run build` OK (`dist/assets/index-BE5aRLWp.js`);
  `repro-diffusion.py` 94 PASS, ALL CHECKS PASSED. Headless Edge CDP against a
  temp-APPDATA backend on :8011 (ollama_url pointed at a fast-refusing stub so
  the first-run view shows): 15/15 checks PASS — 3 cards render with the
  expected names/tags/blurbs, a1111/comfy/openai_images prefills, all three
  profiles PATCHed with the right kind/base_url/model, openai_images
  confirmation, configured list, duplicate-label inline error with no extra
  profile; screenshot reviewed (section renders under the chat cards).
- **Not verified:** no real diffusion server contacted; a1111/comfy adapters
  still Phase 1/2 (profiles save, generate_image reports not implemented).

### 2026-12-28 — diffusion cards: [ test ] probe button

- **Backend:** `diffusion.probe(kind, base_url, model, api_key)` +
  `clean_probe_target` (diffusion.py) and `POST /api/diffusion/test`
  (main.py, `DiffusionTestRequest {kind, base_url, model, api_key}`). Cheap
  GET only, 5s timeout: openai_images → `{base}/models` (Bearer key if
  given; 404/405 falls back to GET `{base}`), a1111 → `/sdapi/v1/sd-models`,
  comfy → `/system_stats`. Returns `{ok, status, detail}`; invalid kind /
  non-http / empty base_url → 422. a1111/comfy details carry the honest
  "adapter lands in Phase 1/2 (generate_image not wired yet)" note.
- **Frontend:** EngineIntro.jsx shared diffusion card form gains a
  `[ test ]` ghost button beside `[ add profile ]` (disabled while testing
  or with an empty base_url) → inline `// reachable: <detail>` /
  `// unreachable: <detail>`; 422s land in the existing error line.
- **Verification:** `npm run build` OK (`dist/assets/index-CPDRa8tc.js`);
  `repro-diffusion.py` 110 PASS (was 94; +16 probe checks incl. stub GET
  handler, 404 fallback, 500, non-JSON, unreachable, a1111/comfy, 422s,
  EngineIntro source + bundle checks), ALL CHECKS PASSED.
- **Not verified:** no real diffusion server contacted (stub only); no
  headless browser click-through of the new button (no headless harness
  exists in the repo).

# Su1ra work session — 2026-12-29 (context conservation — AGENTS.md summary + 99% fork)

## Shipped this session (working tree, uncommitted)

1. **`backend/context_summary.py` (new)** — the summary layer.
   - `TEMPLATE` (Goal / Decisions / State / Files / Next / User prefs),
     `MAX_SUMMARY_CHARS` 12000, `SUMMARY_INPUT_CHARS` 24000,
     `SUMMARY_MAX_TOKENS` 1200.
   - `summary_path(conversation_id, code_mode)`: build mode with an active
     project → `<workspace_root>/<project>/AGENTS.md`; casual (and build with
     no active project) → `DATA_DIR/summaries/<conversation_id>.md`.
   - `read_summary` / `write_summary` (capped, `{ok, path, chars}`),
     `inject_summary(sys_prompt, text)` (system-prompt addendum, empty text =
     prompt unchanged), `transcript_text` (thinking stripped, tail-capped),
     `summarize_conversation(conversation, messages, engine, model)` — one
     non-streaming `engine.stream_chat` call with `think=False` (the
     `one_shot_text` pattern), raises so the caller can fall back.
2. **`backend/store.py`** — `forked_to INTEGER` column on conversations
   (migration in `init_db`), exposed in `_conversation_dict` and accepted by
   `update_conversation`; `fork_conversation(conversation_id, system_prompt,
   title)` inserts the new row (same code_mode / model / provider pin /
   temperature / context_length / think), sets the source's `forked_to`.
3. **`save_context` tool (19th, everywhere tier, disableable)** — registry row
   (`tool_registry.py`), TOOLS schema (`main.py`), `execute_tool` branch
   (`agent_loop.py`): writes the summary to the resolved path, result
   `[context saved] <path> · N chars`; empty summary rejected; disabled →
   tier-gate refusal.
4. **`context_warn` NDJSON event** — `agent_loop.context_usage(stats, ctx,
   working)` = real `stats.prompt_tokens` (char/4 fallback) vs the chat's
   `context_length` or `min(server_context, max_context)` from the capability
   probe (then `stats.num_ctx`). `run_tool_loop` emits
   `{context_warn: {used, limit, pct, level}}` after each completed round,
   once per level per request, persisted turns only (sub-agents stay silent).
   `context_warn_pct()` / `context_fork_pct()` read the settings (0.80 / 0.99).
5. **`POST /api/conversations/{id}/fork`** — forces a fresh summary turn
   (falls back to the stored summary, then to none), writes it, creates the
   fork with the summary as a system-prompt addendum, no copied messages;
   returns `{ok, conversation, forked_from, summary: {chars, path, source}}`.
6. **Settings** `context_warn_pct` / `context_fork_pct` in SettingsUpdate +
   GET/PATCH (validated as a pair: `0 < warn < fork <= 1`, 422 otherwise).
7. **Prompt guidance** — casual guidance names `save_context` when armed; the
   build directive carries the "keep AGENTS.md current" CONTEXT note (both
   drop it when the tool is disabled).
8. **Frontend** — `api.js` `onContextWarn` dispatch + `forkConversation(id)`;
   `App.jsx` `ctxWarn` state + per-conversation dismissal set, banner
   (`nudge-bar`) with `[ fork ]` / `[ dismiss ]`, `forkChat()` (fork → switch
   to the new chat → `// forked [a] → [b]` line), `/chats` "→ forked" marker.

## Verification
- `repro-context-fork.py` (new) 76 PASS, ALL CHECKS PASSED — template/path
  resolution, write/read/cap, inject, transcript, registry + schema + arming,
  save_context e2e (casual file, project AGENTS.md, empty rejected, disabled
  refusal), threshold events (warn 80% / fork 99% / none below / once per
  level / char-4 fallback / probe window), fork route (row, addendum, no
  messages, forked_to, stored fallback, empty chat, 404, build project file),
  settings 422s, store migration, frontend source checks.
- No regressions: `repro-extensions-builtins.py`, `repro-subagent.py`,
  `repro-agent-loop.py`, `repro-diffusion.py` all ALL CHECKS PASSED (the last
  two re-run after the rebuild against `dist/assets/index-DCpyTpom.js`).
- `npm run build` OK (`dist/assets/index-DCpyTpom.js`).

## Not verified / deferred
- No live engine was exercised: the summary turn and the threshold events were
  driven by a fake `stream_chat` (stats with `prompt_tokens`). Real Ollama /
  openai_compat usage numbers were not observed this session.
- No headless browser click-through of the banner / fork button (no headless
  harness exists in the repo); the frontend is verified by source + bundle
  checks only.
- No attachment copy on fork (by design, v1); the fork's own summary file
  starts empty (the source chat's file is what seeds it).

# Su1ra work session — 2026-12-29 (VRAM-aware orchestrator eviction)

## Shipped this session (working tree, uncommitted)
- `backend/vram.py` (new): `evict_orchestrator` (auto|always|never, default auto)
  + `vram_budget_mb` (0 = nvidia-smi total − 1 GB headroom) settings,
  `clean_evict_mode` / `clean_budget_mb` (422 on junk), the `decide()` table
  (never / remote / always / auto-over-budget), `is_local_url` +
  `engine_is_local`, `orchestrator_size_mb` (matching GGUF size, else 0),
  `evict()` (engine.unload when the verb exists, else `ollama.unload_model`
  keep_alive 0) and the `evict_for_diffusion` / `evict_for_subagent` wrappers.
- `backend/agent_loop.py`: `_generate_image` evicts before the adapter call and
  appends `· orchestrator evicted (~N MB)` to the `[image ok]` row;
  `run_subagent` evicts when the sub-agent shares the parent engine with a
  different model and adds `[orchestrator evicted — reloads on the next round]`
  under the subagent header (`_format_subagent_result(evict_note=...)`).
- `backend/diffusion.py`: optional profile `vram_mb` (0 = unknown, 1 TB cap,
  422 on junk) + `vram: N MB` in `diffusion_profiles_text()`.
- `backend/main.py`: `SettingsUpdate.evict_orchestrator` / `vram_budget_mb`,
  GET /api/settings returns both, PATCH validates (422) and stores.
- `frontend/src/components/SettingsModal.jsx`: eviction select + VRAM budget
  input in the diffusion section, `vram_mb` field per diffusion profile row,
  payload keys `evictOrchestrator` / `vramBudgetMb`.
- `frontend/src/App.jsx`: `diffusion` state carries `evictMode`/`vramBudgetMb`,
  `saveSettings` sends `evict_orchestrator` / `vram_budget_mb`, props to
  SettingsModal.
- `report/report/repro-vram-evict.py` (new harness), AGENTS.md section +
  layout bullet, fplan item marked BUILT.

## Verification
- `repro-vram-evict.py`: 0 FAIL (settings + profile 422s/round-trips, `decide`
  table, `is_local_url`/`engine_is_local`, e2e generate_image per setting with
  an unload spy, run_subagent same/different model + different engine,
  frontend source checks).
- No regressions: `repro-diffusion.py`, `repro-subagent.py`,
  `repro-context-fork.py`, `repro-extensions-builtins.py`,
  `repro-agent-loop.py` all ALL CHECKS PASSED.
- `npm run build` OK (`dist/assets/index-B0IxE2w1.js`).

## Not verified / deferred
- No real diffusion server or GPU was exercised: the unload path is proven with
  a spy engine, and `total_vram_mb()` (nvidia-smi) was not observed returning a
  real number in this session.
- Vision-aware tool result deferred: a tool row cannot carry an `images` field
  (the tool role has no image channel), so including the generated image would
  mean re-sending it as a user message — out of scope here.
- `image_start` / `image_done` events deferred: `execute_tool` emits no events.
- The reload time is not measured (`· orchestrator reloaded (8.2s)` not
  implemented); the tool row only reports the eviction and its size estimate.

---

# 2026-12-29 — image_start / image_done events (diffusion spinner)

Closes the item deferred from diffusion Phase 0 and the VRAM-eviction work: the
UI now shows a spinner while a diffusion image renders instead of a silent
`// running tool: generate_image ...` line for 30s–5min.

## Backend (`backend/agent_loop.py`)
- `ToolContext.events: list = field(default_factory=list)` — the mid-tool event
  channel. `execute_tool` still emits nothing; a long tool appends to this list.
- `_drain_events(ctx)` pops the whole list and returns it as a list of event
  dicts; `run_tool_loop` yields each one.
- The non-subagent branch now runs `asyncio.create_task(execute_tool(...))` and
  polls every 50 ms, draining and yielding while the task is still running,
  then drains once more after `task.result()`. Without the task both events
  would only arrive after the render finished. `finally: if not task.done():
  task.cancel()` preserves the disconnect semantics (closing the parent
  generator cancels the tool task).
- `_generate_image` appends `image_start {profile, prompt (120-char preview),
  width, height}` right before the VRAM eviction + adapter call, and
  `image_done {ok: true, filename, elapsed}` after the attachment is stored, or
  `image_done {ok: false, error}` on an adapter failure / failed attachment
  save. Argument-validation rejections return before the render starts, so they
  emit no events. Event order per call: `tool_start` → `image_start` →
  `image_done` → `tool`. The `[image ok]` row format is unchanged.

## Frontend
- `api.js`: `onImageStart` / `onImageDone` dispatch, mirroring
  `onToolStart` / `onTool`.
- `App.jsx`: `pendingImageRef`; `onImageStart` pushes a system line
  `// generating image (profile · WxH) ...` with `spinner: true`;
  `onImageDone` rewrites that same line to `// image ready: <file> · <Ns>` or
  `// image failed: <error>` and clears the flag.
- `ChatView.jsx`: a system message with `m.spinner` renders
  `<span className="image-spinner" />` before the text.
- `index.css`: `.image-spinner` (8px ring, accent border, transparent top) +
  `@keyframes image-spin` (0.8s linear).

## Verification
- `repro-diffusion.py`: 120 checks, ALL CHECKS PASSED. New checks: the
  `tool_start/image_start/image_done/tool` sequence twice in one round, both
  `image_start` payloads (profile + prompt preview + size), both `image_done`
  payloads (ok + filename + elapsed), `ctx.events` drained empty, the HTTP-500
  path (`image_done ok=false` with the error, still after `image_start`), and
  frontend source checks (api.js dispatch, App.jsx handlers, ChatView spinner,
  index.css keyframes) + the rebuilt bundle.
- No regressions: `repro-vram-evict.py` 0 FAIL, `repro-context-fork.py` all
  checks passed, `repro-agent-loop.py` ALL CHECKS PASSED (the parent event
  sequence still matches the direct `run_tool_loop` sequence).
- `npm run build` OK (`dist/assets/index-DdFBw2tV.js`).

## Not verified / deferred
- No real diffusion server was exercised: the events are proven against the
  stub HTTP server in the harness, not against a live render, so the real
  spinner duration is unmeasured.
- The spinner is a static CSS ring — no elapsed-time counter in the line.
- Vision-aware tool result still deferred (unchanged).


# 2026-12-29 — installer rebuild (context conservation + VRAM eviction + image events)

Rebuilt `packaging\output\Su1ra-setup-x64.exe` on `493aa9b` via
`packaging\build-windows.bat` (yarn build → PyInstaller → ISCC 19.2s).

- Output: 30,847,709 bytes, ProductVersion 0.3.3, SHA256
  `c0ec5afdf25980a0e198e3a12def6584079b63a6a3d2e6e5c64ef5044cd601e3`.
- Not uploaded to the GitHub release.

# 2026-12-29 — update banner: layout + real in-app download

Two user-reported problems with the update banner, both fixed.

- Layout: `.nudge-row .prompt-note` now `flex: 1 1 auto; min-width: 0; margin: 0`
  (the stray 6px top margin came from the shared `.prompt-note` rule), buttons
  `flex: 0 0 auto; white-space: nowrap`, and `.nudge-bar` gained a bottom border
  + faint background so it reads as a deliberate strip between ChatView and the
  composer. Same classes, so the context-warn banner benefits too.
- Download: `[ download update ]` no longer calls `window.open(url,'_blank')`
  (pywebview routes `_blank` into the in-app browser pane; github.com blocks
  iframing → blank white pane). New `POST /api/update/download` →
  `updates.download()` streams the release asset into
  `~/Downloads/Su1ra-setup-x64.exe` (`-2`… when taken) and answers
  `{ok, path, bytes, filename}` / `{ok: false, error}`. https + github host
  guard, 300s timeout, 200 MB cap, non-`.exe` url refused. Frontend
  `api.downloadUpdate` + `runUpdateDownload` with a `[ downloading… ]` busy
  state and an inline `// saved to <path>` / error line.

Verification: `python report/report/repro-update-check.py` ALL PASS (added the
url guard, streaming download against a fake httpx client incl. `-2` suffix and
500/oversize/empty/non-exe/foreign-host paths, route wiring, frontend source
checks); `npm run build` OK (`dist/assets/index-C28gws3v.js`).

Not verified: no real GitHub asset was downloaded end to end (the harness fakes
httpx), and the banner was not eyeballed in the running desktop shell.


# 2026-12-29 — installer rebuild (update banner layout + in-app download)

Rebuilt `packaging\output\Su1ra-setup-x64.exe` on the update-banner/download fix
via `packaging\build-windows.bat` (yarn build → PyInstaller → ISCC 19.8s).

- Output: 30,855,270 bytes, ProductVersion 0.3.3, SHA256
  `027e02a78cf1194e4758aed19040794bbc15be8a35eb23e2f49243db7023d27d`.
- Not uploaded to the GitHub release.


# 2026-12-29 — installer rebuild (diffusion bare-host → /v1 fix)

Rebuilt `packaging\output\Su1ra-setup-x64.exe` via `packaging\build-windows.bat`
(yarn build → PyInstaller → ISCC 18.3s), picking up the uncommitted
`backend/diffusion.py` change (bare host:port base_url → `/v1` for
`openai_images`; probe tries `/v1/models` first).

- Output: 30,854,031 bytes, ProductVersion 0.3.3, SHA256
  `3d07a96074cec71192ab408d45ab32ad117f91c54fc62676a6b2a9370998970f`.
- Not uploaded to the GitHub release.


# 2026-12-29 — generate_image failure fallback + 404 detail (89ff0f6)

- `agent_loop._generate_image` failure text now appends `[fallback: the image was
  NOT generated. Do not retry more than once. Reply to the user with the prompt
  text you used ("<prompt>") …]` so the model answers with a usable prompt
  instead of just reporting the error.
- `diffusion._openai_images` non-200 error: empty body falls back to the HTTP
  reason phrase; 404 names the endpoint URL + a base_url hint; 400/422 with
  model/not-loaded text adds a load-a-model hint.
- `generate_image` tool description + casual guidance tell the model to reply
  with the prompt on failure.
- Harness `repro-diffusion.py`: 124 PASS (added 404-empty-body, fallback text in
  execute_tool + tool row, description check).
- Live sd-server on :8368 was unresponsive again (probe 0, generate timed out at
  20s) — the real end-to-end image path is still unverified.


# 2026-12-29 — per-profile diffusion timeout_s (49bc893)

The user's slow GPU render took 394s (9 steps @ 43s/it) and hit the hardcoded
180s `DEFAULT_TIMEOUT` — the tool reported `[image error: … did not answer
within 180s]`, the model retried, and the server was left rendering a second
image. Fix: `diffusion_profiles` entries gain an optional `timeout_s`
(0/absent = 180s default, cap 3600s = 1h), validated by `_clean_timeout_s`
(422 on bad values), used as the budget in `generate_image` (`timeout` arg >
profile `timeout_s` > `DEFAULT_TIMEOUT`), shown in the profile listing
(`timeout: 600s`) and editable in Settings → Diffusion profiles.
- `repro-diffusion.py`: ALL CHECKS PASSED (added profile timeout_s budget,
  cap/non-number ValueErrors, round-trip, listing text).
- `yarn build` OK (`dist/assets/index-D9f4dYt3.js`).
- Not verified against the real sd-server; installer not rebuilt for this yet.


# 2026-12-29 — generate_image sampler/scheduler + model-chosen settings (e7b6758)

- `generate_image` gains `sampler` and `scheduler` args (e.g. euler, dpmpp_2m /
  karras, uni_pc) sent as `sampler`/`scheduler` in the images/generations body;
  per-call arg > profile default > omitted (server default). Result header and
  result dict echo them (`sampler euler · scheduler uni_pc`).
- `diffusion_profiles` entries gain `sampler`/`scheduler` (trimmed, 60-char cap,
  validated; shown in the profile listing; editable in Settings → Diffusion
  profiles).
- Tool description + casual guidance tell the model: the user may name settings
  in chat (steps, cfg, width/height, seed, sampler, scheduler) — pass them; when
  not specified, pick sensible values for the model (turbo/distilled: 4-9 steps,
  cfg 1; normal: 20-30 steps, cfg 5-7).
- Harness `repro-diffusion.py`: ALL CHECKS PASSED, 142 PASS (added body fields,
  profile defaults, per-call override, caps, listing text, header/result echo,
  schema args). `yarn build` OK (`dist/assets/index-yTuN8qcZ.js`).
- Unchecked against the real sd-server; installer not rebuilt for this yet.


# 2026-12-29 — installer rebuild (timeout_s + sampler/scheduler)

Rebuilt `packaging\output\Su1ra-setup-x64.exe` via `packaging\build-windows.bat`
(yarn build → PyInstaller → ISCC 12.9s) on `754163e` (per-profile timeout_s +
generate_image sampler/scheduler). The earlier build attempt was killed mid-run
and left `frontend/dist` with only `fonts/` — rebuilt the frontend first.

- Output: 30,859,025 bytes, ProductVersion 0.3.3, SHA256
  `01dd120ab5d66c75f2ed9742a1d913c013b553ff94bee760179a90adf2521a68`.
- Not uploaded to the GitHub release.


# 2026-12-29 — diffusion profile steps field + sd-server model awareness

- `diffusion_profiles` entries gain `steps` (0 = server default, 1-100;
  `_clean_steps`, validated, shown in the profile listing, editable in
  Settings → Diffusion profiles). Resolution: per-call `steps` arg > profile
  `steps` > omitted (server default). Result header/result dict echo `steps N`.
- `sd_server_status(profile)` (best-effort, never raises): GET
  `{root}/sdcpp/v1/models/status` (a base_url ending in `/v1` is stripped back
  to the root via `_sd_base`), plus the matching recipe's defaults from
  `/sdcpp/v1/recipes`; returns `{ok, state, recipe, models, defaults}` or None
  for non-sd-server (404/405/non-JSON/unreachable). `sd_status_text()` renders
  `recipe X · state Y · model … · defaults: steps 9, cfg 1, sampler euler,
  1024x1024`.
- `generate_image`: on a 503/`model_not_loaded` (or any adapter error) it asks
  `sd_server_status`; when the state is not `configured` the error says
  "the diffusion server has no model loaded (state unconfigured) — load a model
  in the diffusion server (or its WebUI) first; …" instead of a raw HTTP error.
  Successful tool rows append `[server model: …]` when the probe answers.
- Harness `repro-diffusion.py`: ALL CHECKS PASSED, 154 PASS (added steps
  default/override/omitted/cap/non-number/round-trip/listing, sd_server_status
  reads recipe/models/defaults, /v1 strip, sd_status_text, 404 → None, 503
  unconfigured → clear message; stub gained `http503` + 404 for the status
  path; markdown link line found by regex over all lines). `yarn build` OK
  (`dist/assets/index-zvbAevZA.js`).
- Installer rebuilt 20:43: 30,862,434 bytes, ProductVersion 0.3.3, SHA256
  `dcbabc158543e91c97e87e69256f510cfbae7361e1cb9e2ab3428f4236d253d9`. Not
  uploaded.
- Unchecked against a live sd-server render (server was flaky/unresponsive
  this session); the probe was verified against the stub only.
