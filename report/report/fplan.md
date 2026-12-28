# Su1ra future plans

Living list — newest on top. Checked items move to `session-log.md` when built.
(Shared list: both human and assistant update as things get agreed.)

## Approved / queued
- [ ] **Extensions manager (proposed 2026-12-28; Phase 0 BUILT 2026-12-28,
      uncommitted — Phases 1-4 pending).** One new
      `ExtensionsModal.jsx` window — reachable from Settings and a new `/ext`
      command — instead of more fields in SettingsModal. Four tabs:
      - **1. Tools (custom functions)** — `DATA_DIR/extensions/tools/<name>/`
        holds `manifest.json` + a script. Manifest: name, description,
        parameters (JSON Schema), runtime `python|shell|http`,
        entry/command/url, timeout, modes, execution `sandbox|host`, approval
        `never|always`. The loader merges each into the offered list as
        `custom__<name>`. Python/shell run through the existing runner
        (sandboxed by default); `host` is opt-in behind a red warning +
        per-call approval; HTTP reuses the SSRF guard. Hot reload by mtime.
      - **2. MCP servers** — `DATA_DIR/extensions/mcp.json`
        `{name, transport: stdio|http, command/args/env | url/headers,
        enabled, auto_start}`. New `backend/mcp.py`: JSON-RPC 2.0 client;
        `tools/list` → OpenAI schemas named `mcp__<server>__<tool>`;
        `tools/call` at dispatch. stdio spawned via `child_spawn_kwargs()` +
        the pidfile/atexit kill discipline; HTTP streamable/SSE; a
        `[ test connection ]` button; per-tool disable; cap on offered tools.
      - **3. Skills** — `DATA_DIR/extensions/skills/<name>/SKILL.md` with
        frontmatter (name, description, when_to_use) + optional scripts.
        Always-on (appended after the build directive, never replacing
        sysp.txt) or on-demand via `/skill <name>` or a `use_skill` tool.
      - **4. Built-ins** — a registry table (id, tier, modes, can_disable,
        description) extracted from TOOLS into `backend/tool_registry.py`;
        toggle = a `disabled_tools` JSON setting; `chat()` filters TOOLS /
        EVERYWHERE_TOOLS; prompt guidance derives from the filtered set.
        Feature toggles: web_search/fetch_url, build_pptx/doc builders,
        request_resources, get_datetime, auto-context listing note,
        auto-title, sysmon, /web pane, editor pane, update check. NOT
        disableable: workspace boundary, no-delete rule, tier gate, SSRF
        guard, sandbox default.
      - **Openness:** files, not DB rows, in `DATA_DIR/extensions/`; hot
        reload; import/export with a trust prompt; per-mode/per-chat scoping;
        an empty dir = today's behavior exactly.
      - **Risks:** custom tools + stdio MCP = arbitrary code execution (trust
        step, sandbox default, host behind approval, show the exact command);
        prompt injection from MCP descriptions/results; context bloat (token
        estimate per server/tool); Windows process leaks (Job Object /
        pidfile); the frozen app's python must come from
        `runner.python_exe()`.
      - **Phases:** 0 — tool_registry + `disabled_tools` + filter + guidance
        fix + Built-ins tab (~half day) — **BUILT 2026-12-28** (see
        session-log; harness repro-extensions-builtins.py 46 checks pass;
        modal click-through not verified — browser tool gate refused); 1 —
        custom tools (~1-2 days); 2 — MCP client, stdio then HTTP/SSE (~2-3
        days); 3 — skills packs + `/skill` (~1 day); 4 — import/export,
        per-chat scoping, approval prompts (~1-2 days). Non-tool feature
        toggles (listing note, auto-title, sysmon, /web, editor, update
        check) still to do.
      - **Adjacent ideas that fit the same manager:** per-tool approval
        prompts; tool permissions/capabilities (network/workspace/host);
        custom slash commands; custom system-prompt packs; model presets;
        custom web-search providers; custom artifact builders; custom themes.
      - **Grounding:** TOOLS at `backend/main.py:284`; tiers `main.py:888-889`;
        chat picks TOOLS vs EVERYWHERE_TOOLS `main.py:2614`; dispatch chain
        `main.py:2936-3113` with the tier gate; the build directive names
        tools literally `main.py:2691+`; no MCP anywhere; no skills concept;
        settings via `store.get_setting`/`set_setting` + GET/PATCH
        `/api/settings`; `launch_profiles` is the user-defined-entries model;
        safety rails (`safe_join`, no delete tool, `sandbox.py`, runner caps,
        SSRF guard, `python_exe`, `child_spawn_kwargs`).
- [ ] **Per-engine feature toggles + first-class engines (discussed 2026-12-19, NOT started).**
      Today the mmproj / mtp / engram toggles exist ONLY for llama.cpp: the
      settings keys are llama.cpp-named (`launch_llamacpp_mmproj|mtp|engram`),
      `options()` exposes them under `llamacpp` only, and SettingsModal renders
      them only under the llama.cpp launcher. The other engines are basic:
      - **Ollama** — full native provider (install, start, pull, think levels,
        unload, model catalog); mmproj/mtp are handled by Ollama itself, so no
        toggles are needed there.
      - **LM Studio** — only `lms server start` + probe `:1234`; no model
        picker, no launch flags, no feature toggles (its own UI owns loading).
      - **Unsloth** — not a profile at all; only reachable as a hand-written
        custom start command.
      - **Strata / tqLLM / anything else** — custom profile only (user types
        the command; su1ra spawns + probes).
      The GGUF detection helpers (`detect_aux`, `engram_info`,
      `gguf_context_length`) are engine-agnostic header readers, so they can
      be reused by any GGUF-based engine that accepts flags — nothing consumes
      them yet besides llama.cpp.
      Work when picked up: a generic per-engine feature-toggle contract
      (detect → flags → persisted settings, not `launch_llamacpp_*`-named),
      Unsloth as a first-class launch profile, LM Studio model listing +
      launch options, and a frontend→backend toggle shape that is not
      llama.cpp-specific.
- [x] **Multi-engine support (the v2 spec, since deleted) — BUILT 2026-12-10, v0.3.3.**
      Adapter layer (`backend/engines/`: base chunk contract, registry,
      `ollama_native` wrapping the existing ollama.py, one generic
      `openai_compat` for every /v1 server — llama.cpp, LM Studio, vLLM,
      SGLang, Strata, tqLLM). Settings key `provider` (`ollama |
      openai_compat`) + `compat_base_url`/`compat_api_key`/`compat_max_tokens`;
      per-chat provider pinning (birth-stamped, `titled_manually`-style NULL =
      follow global). Deliberate naming deviation from the v2 spec: the new
      key is `provider`, NOT `engine` — `engine` was already the Ollama device
      selector (auto/cpu/gpu), renaming it would break the DB/API + the
      repro-engine-switches harness. Command dispatch is per-engine with
      `verb_caps` exposed via `/api/status`; unsupported verbs answer with a
      standard `// … has no equivalent on <engine>` line (the v2 "no frontend
      changes to the command set" rule kept). `/connect` on compat = full
      diagnostic probe; `POST /api/provider/test` backs `[ test connection ]`.
      Harnesses: repro-engines-adapter.py, repro-engines-commands.py.
- [x] **GUI launch profiles — built 2026-12-10** (`backend/launch_profiles.py`).
      Start servers from the GUI: llamacpp preset (finds `llama-server`, scans
      ~/models · ~/Downloads · ~/.cache/llama.cpp for GGUFs, free-port picker,
      context fixed at launch — that is WHY the picker exists), lmstudio preset
      (`lms server start`, fire-and-forget), and user custom profiles (settings
      key `launch_profiles` = [{name, command, cwd, url}], `{port}` gets a free
      port). Spawned servers live in the same discipline as Ollama's: atexit
      kill-on-close, /eject stops them under compat, user-started servers
      never touched. Restart bug fixed 2026-12-10 (user-reported: after app
      restart, launch "never started" — orphaned server from a hard-killed
      session held :8080, launches silently drifted to :8081 while the saved
      URL stayed 8080): pidfiles + `_reclaim_stale()` kills OUR previous-
      session server (verified via /proc cmdline; foreign pids untouched),
      adopt-if-answering before spawning, `launch_llamacpp_gguf` memory so
      one-click relaunches the model that worked, URL saved unconditionally on
      spawn (probe only grades readiness — llama.cpp answers 503 while the
      GGUF loads, probe now rides that out up to 120s), every launch line
      shows the ACTUAL url + model. Harness: repro-engines-launch.py.
- [x] **`/term` — built 2026-12-10.** The user's own shell in the right pane
      (`POST /api/term/open|input|close`, PtySession PTY, xterm 6 renderer —
      zero new deps). One session, re-open replaces (no orphan shells), dies
      with pane + backend. HARD RULE, structurally enforced: user-only, NEVER
      a model tool (TOOLS has no term surface; harness asserts it).
      Harness: repro-engines-term.py.
- [x] **Casual tool tiers — built 2026-12-10** (user ask: "casual can't read
      docs; also what about scipy math?"). Tools split into read/compute
      (`read_document`, `request_resources`, `run_python`, NEW `run_shell`
      — bash under the SAME bwrap/WSL sandbox, stdin-fed script) armed in
      casual, vs act (`ws_*`, builders) build-only. The mode flag is product
      intent; the SANDBOX is the safety boundary. Armed-tool gate refuses
      non-armed tools (leaky model → one-line "switch to build mode").
      Casual system prompt gains a run-numbers-don't-guess guidance line.
      Harness: repro-casual-tools.py (contains a live sandbox-containment
      check: home hidden, a touch inside $HOME never lands on real disk).
- [x] **Small QoL batch — built 2026-12-10:** /build nudge (casual asks
      matching NUDGE_RE get a `[ switch to /build & resend ]` banner; compute
      asks never match — regex test cases in the harness), /purge with
      click-to-confirm banner (`/purge confirm` for keyboard; settings/models
      untouched), click-to-rename chat title (same store path as /rename,
      blocks auto-title). All in App.jsx + index.css.
- [x] **v0.3.3 release prep — done 2026-12-10:** README rewritten around "any
      local inference server" (multi-engine section, engine-layer diagram,
      Ollama-centric claims diluted, new command rows), version bumped in
      package.json + brand-ver + README, `packaging/su1ra.spec` hiddenimports
      gained engines.* + launch_profiles + the previously-missing modules
      (old spec froze a binary that would crash on first engine dispatch),
      frontend rebuilt, Linux bundle rebuilt + verified (260 MB tar.gz, engine
      modules confirmed embedded). Windows installer NOT rebuilt —
      PyInstaller cannot cross-compile; run `packaging\build-windows.bat` on
      the Windows box (WSL + Inno Setup 6).
- [x] Auto-context listing injection (always) + mandatory tool-use sentence — built 2026-10-09 (backend only, in installer below)
- [x] README v0.3.0 refresh (workspace section, /mkdir + /cd rows, modes-compared note, Ollama troubleshooting pointer, version strings) — written 2026-10-09, screenshots left for human
- [x] File import Tier 1 (images) + Tier 2 (documents: pdf/docx/pptx/xlsx/csv/text/code) + app-wide drag & drop (incl. Wayland/Hyprland) — built 2026-10-13
- [x] `/web` replaced with an in-app browser pane (split view, URL bar, engine picker, back/fwd/refresh) + page badge (✓ html / ✗ js / ✗ blocked) + `[ summarize page ]` for HTML pages — built 2026-10-13
- [x] Web search `/web` + `/webf` (DDG scrape with custom-API fallback, SSRF-guarded fetch, settings UI) — built 2026-10-13
- [x] Web search captcha flow: DDG bot-challenge detection → in-app `[ solve captcha ]` button → native DDG popup → cookies handed to the backend; distinct "no internet connection" errors — built 2026-10-13
- [x] Web search rework 2026-10-13: **captcha/cookie flow REMOVED** (proved unworkable — DDG's anomaly.js challenge is fingerprint-based, cookies never captured, and each query needed the browser open). Replaced with: multi-target free scrape (DDG → DDG Lite → Mojeek → Startpage) as best-effort fallback; API is the real path; if the API returns 429/quota the app offers a `[ try free scrape ]` button; `/webf` now detects JS-rendered pages and says so instead of summarizing 20 chars
- [x] **`/web` replaced by an in-app browser pane** 2026-10-13 (final shape). All search machinery DELETED — `backend/websearch.py`, `/api/web/search` + `/api/web/fetch`, the search-API settings box, `/webf`, the scrape, the captcha flow. `/web <url or query>` now opens the right-hand split pane as a lightweight browser: URL bar, back/forward/refresh, engine dropdown (Google/Brave/DDG/Yandex/Bing, default Bing), sandboxed iframe, `[ open externally ]`. Google/Brave/DDG block framing (X-Frame-Options) so the pane shows a hint + the external escape hatch; Bing/Yandex frame fine. No API, no key, no scraping.

- [x] Browser pane fixes 2026-10-13 (late): result clicks load in the pane (pywebview nav handler replaced), Bing `ck/a` redirect unwrapping so `[ summarize page ]` works, compact `// summarize page: <title>` chat line, summarize works on a fresh start (no chat yet), pane divider drag no longer sticks + width clamp — details in `session-log.md`

## Next up (discussed 2026-12-10, not started)
- [x] One-click llama.cpp installer — built 2026-12-10 (user's plan: detect
      dGPU -> stack-specific build; no dGPU -> iGPU RAM >= 8 GB -> vulkan,
      else cpu). engine_installer.py + /api/engine/install/llamacpp +
      LlamaCppInstall.jsx. Harness repro-engine-install.py. Live-download
      NOT yet exercised (GitHub API + a real asset fetch still untested —
      first real install is the test).
- [ ] launcher-win.bat rename-proofing (Linux twin fixed 2026-12-10: venv
      baked-in paths broke after the folder rename project 2 → project 2SUTRA;
      launcher now calls .venv/bin/python by explicit path. The .bat still
      relies on activation-style paths — same bug class, and a Windows venv
      has the exact same rename fragility)
- [ ] ENGINES.md (v2 spec deliverable, still owed): architecture, provider-vs-
      engine naming note, how to add an engine, error matrix
- [ ] Verify the global stop button actually cancels an openai_compat stream
      (built for Ollama, mechanism should be engine-agnostic — UNVERIFIED)
- [ ] request_timeout setting (v2 spec §4 leftover)
- [ ] Phase 2 per the v2 spec: launch profiles are IN, remaining: anthropic-
      compat adapter, per-engine extras panels (LM Studio runtime load/unload),
      richer launch-profile form (gpu layers, parallel slots, log pane)
- [ ] README screenshots: still 2026-10-06 era — casual chat + build mode +
      the new engine picker/launch buttons deserve fresh ones

## Updates without a full re-download (discussed 2026-12-19, A done; C/D not started)

Two separate problems: (1) NOTIFICATION that a new version exists (cheap),
(2) DELIVERY of the new bytes (expensive). Solve #1 first.

- [x] **A. In-app update check against GitHub Releases — DONE 2026-12-19, commit
      `277af4c`** (`backend/updates.py`, `GET /api/update/check`, App.jsx
      dismissible banner; harness repro-update-check.py 23/23).
      **Same-version rebuilds (commit `8c73c4a`):** the installer writes
      `{userappdata}\su1ra\build-stamp` (epoch seconds, Inno `[Code]`
      `ssPostInstall`); `updates.check()` compares the release asset
      `updated_at` against it (`is_newer_build`, 60s skew tolerance) and the
      banner shows "newer build of this version" when the tag is unchanged.
      Dev runs fall back to the newest source mtime. An installed 0.3.3
      without a stamp never raises the same-version banner until a stamped
      build is installed.
- [ ] **B. Inno Setup built-ins** — limited; worse UX than an in-app banner. Skip.
- [ ] **C. Real deltas:**
      - C1 file-level diff updater (~1 day, ~2 MB typical update) — DON'T hand-roll;
        a half-applied custom updater bricks installs.
      - C2 **Velopack** (maintained Squirrel successor) — wraps the existing
        PyInstaller one-folder output, produces Setup + delta packages,
        `UpdateManager` API (`checkForUpdates`/`downloadUpdates`/
        `applyUpdatesAndRestart`). Deltas typically 1–5 MB. Half a day to wire
        into `build-windows.bat`. The only option that gives real deltas without
        writing an updater from scratch.
      - C3 MSIX / App Installer — Windows-native background updates but painful
        to package a PyInstaller app. Not worth it solo.
- [ ] **D. Portable zip as primary artifact** — no installer for updates; unzip
      over the old folder (what llama.cpp itself does). Removes the "run
      setup.exe again" friction; doesn't reduce bytes.

**Recommendation:** (1) now — `APP_VERSION` + `/api/update/check` + banner;
(2) next — wire Velopack into `build-windows.bat` so the banner's update button
does a delta + restart; (3) never — hand-rolled diff updater or MSIX.

**Prerequisite:** the version is duplicated in three places
(`frontend/package.json`, `App.jsx` brand-ver, `packaging/su1ra.iss`) and they
drifted — that is why the installer was stale at 0.3.2. An update checker needs
one source of truth (`APP_VERSION` in `main.py` or a root `version.txt`, stamped
into `su1ra.iss` and the frontend by the build script).

## llama.cpp aux files: mmproj + mtp auto-detect (implemented 2026-12-19)

- [x] **A. Classify .gguf by filename** — `launch_profiles._gguf_kind()`:
      `mmproj` (substring), `mtp` (prefix mtp-/mtp_, suffix -mtp/_mtp, infix
      -mtp-/_mtp_), else `model`. `find_ggufs()` now returns models only (aux
      files no longer pollute the picker).
- [x] **B. `detect_aux(model_path)`** — scans the model's own directory for
      mmproj/mtp files, ranks exact stem > token overlap > shortest name; a
      lone candidate in the folder wins. Returns `{mmproj, mtp}` (path|None).
      `options()` exposes `llamacpp.aux` (per-model map) + `mmproj_enabled` /
      `mtp_enabled`.
- [x] **C. Auto-attach on launch** — `launch()` appends `--mmproj <f>` and
      `--spec-type draft-mtp --spec-draft-model <f>` when detected and the
      toggle is on (default ON); result carries `aux: {mmproj, mtp}`.
- [x] **D. Persistent frontend toggles** — settings keys
      `launch_llamacpp_mmproj` / `launch_llamacpp_mtp` (PATCH bool, GET bool,
      default true); SettingsModal shows a checkbox per detected aux file
      (`mmproj — mmproj-BF16.gguf`, `mtp — mtp-gemma-4-E2B-it.gguf`), disabled
      when none detected, saved via `commitNow` (immediate PATCH).
- Caveat: `launch()` adopts an already-answering server on the port — in that
  case the aux flags are NOT applied (the running server keeps its own args).
- Harness: `report/report/repro-llamacpp-aux.py` (22 checks, ALL PASS).
  Live-verified: `/api/provider/launch/options` on the real Downloads folder
  returns the gemma model with both aux files; PATCH/GET round-trip and
  persistence across a backend restart verified on a scratch port.
- [x] **E. Context labels (commit `b5c1e4a`)** — `server_context` (llama.cpp
      /props n_ctx = launch `-c`) vs `max_context` (TRAINED window from the
      GGUF header `<arch>.context_length`, `gguf_context_length()`; /v1/models
      fallback). `/api/model/ctx` + `/api/model/caps` return both; SettingsModal
      shows "trained 128k" + a separate "// server context: 8k" line and warns
      only above the trained window. `registry.reset_cache()` on a
      compat_max_tokens PATCH + `get_engine()` re-syncs `max_tokens_default`
      (the stale 512 cap that truncated gemma at exactly 512 tokens).
      NOT yet click-verified in the running app.

## Qwen4 Engram lazy-load toggle (implemented 2026-12-19, commit `5243e79`)

- [x] **A. Detection** — `launch_profiles.engram_info(model_path)` reads the
      GGUF header (`_gguf_kv`): `general.architecture` starting with `qwen4`
      OR a `per_layer_token_embd` tensor name → `{detected, arch, table_gib}`.
      `table_gib` is a rough size hint (0 when the header lacks the keys).
      `options().llamacpp.engram` exposes it per model.
- [x] **B. Launch flag** — when detected AND the toggle is on, `launch()`
      appends `--load-mode mmap --lazy-mode on` (the table is read from disk
      on demand instead of staying resident in RAM/VRAM; `--lazy-mode`
      requires mmap, so both are passed explicitly). Result carries
      `aux.engram = "lazy"`.
- [x] **C. Persistent toggle** — settings key `launch_llamacpp_engram`
      (default ON, absent = enabled; PATCH bool, GET bool); SettingsModal
      shows `engram — <arch> · ~<n> GiB (stream from disk)` with a checkbox,
      disabled when none detected.
- [x] **D. Installer rebuilt** — `packaging/output/Su1ra-setup-x64.exe`
      rebuilt 2026-12-19 with the engram code (commit `953a51f`, still
      v0.3.3; SHA256 `8cda5123…`). Not uploaded to the GitHub release yet.
- Caveat: NOT yet tested against a real Qwen4 GGUF (download pending); the
  flags were verified present in the user's `llama-server --help` only.
  Same adoption caveat as aux: an adopted running server keeps its own args.
- Harness: `report/report/repro-llamacpp-aux.py` covers engram detection +
  toggle round-trip.

## v2 ideas (discussed, unapproved)
- [ ] Browser pane: track in-iframe navigation (links clicked INSIDE a page) so summarize uses the page actually shown
- [ ] Browser pane: "ask about this page" from chat (pane URL as context), not just the button
- [ ] In-chat allow/disallow approval popup for out-of-bounds ops (pausable agentic loop)
- [ ] `/mkdir` scaffolding contents (bare folder vs starter files)
- [ ] History-stripping of superseded artifacts (context savings on long revision chains)
- [ ] Preview slide/scroll-state preservation across reloads
- [x] **WSL sandbox backend for Windows tool runs** — built + verified 2026-10-16.
      Task doc deleted 2026-12-19 (was `wsl-sandbox-done.md`; all acceptance boxes ticked except the
      Linux regression run, which needs a Linux box). Decision of record stands:
      WSL2 + bubblewrap chosen over Windows-native options (AppContainer reads
      user files, Windows Sandbox is Pro-only, Docker = WSL underneath anyway).
      Implemented as: `wsl_probe()`/`wsl_wrap()`/`win_to_wsl()` in sandbox.py,
      `run_python(backend=)` stdin-fed WSL branch in runner.py, `sandbox_backend`
      setting (auto|wsl|off) + boot warm probe in main.py, SettingsModal select
      + README "WSL (Windows only)" section. Verified: harness 14/14 on real WSL
      + 7/7 failpaths + in-app e2e (qwen3.5:0.8b tool block: uid 65534, cwd
      /work, no /mnt, net blocked, write-back hit the active project on
      Windows). Full account: `session-log.md` 2026-10-16 close-out.
      2026-12-10: the WSL wrapper gained a `tail=` param (bash -s for
      run_shell — same stdin discipline), and run_shell reuses this whole
      backend.
- [ ] GitHub releases: **v0.3.3** (+ optional v0.2.0 fallback) — the Windows installer is REBUILT (2026-12-19, commit `953a51f`, SHA256 `8cda5123…`, still v0.3.3); remaining: upload the new exe to the release + checksums + terminal-styled landing page wired to `releases/latest/download/Su1ra-setup-x64.exe`

## Parked / someday
- [ ] **Video import (Tier 3 of file-import)** — ON HOLD 2026-10-13, awaiting use case.
      A vision model sees images, not video, so something must convert video → images.
      Options discussed (best last):
        - Frame extraction via ffmpeg (N evenly-spaced frames) — easiest, weakest.
        - Scene-change detection via ffmpeg (`select='gt(scene,0.4)'`) — fewer, more
          meaningful frames; same dependency as above.
        - Audio transcription (whisper) — often the BEST for real content (lectures,
          talks): the substance is spoken, and text is cheaper on context than frames.
          Heavier dep (model download, Windows packaging risk).
        - Hybrid (recommended when we pick it up): transcript + scene frames, with
          graceful fallback (no audio → frames only; no ffmpeg → clear message).
      Open questions before building: what are the videos (lecture? clip? screen
      recording?), are they mostly silent, and is a whisper model acceptable?
      Suggested first step: ffmpeg layer only (frames + scene detection), add
      transcription later if the use case warrants.
- [ ] Custom frameless chrome revisit (newer pywebview or different shell)
- [ ] Delayed taskbar-icon set (dropped during frameless work)
- [x] Real `.pptx` generation path — shipped as the `build_pptx` tool (structured outline → python-pptx deck + self-contained HTML slide player in the artifact pane), 2026-10-13
