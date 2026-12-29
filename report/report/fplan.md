# Su1ra future plans

Living list — newest on top. Checked items move to `session-log.md` when built.
(Shared list: both human and assistant update as things get agreed.)
Last cleaned 2026-12-28: every item built as of today was purged (history in `session-log.md`).

## Approved / queued
- [ ] **Diffusion profiles: `steps` field + sd-server model awareness (proposed
      2026-12-29, NOT started).** Two gaps the user hit while generating
      images from chat (screenshots 2026-12-29):
      - **A. `steps` on the diffusion profile.** Settings → Diffusion profiles
        has timeout / sampler / scheduler / VRAM / model / API key but no
        `steps`; the user asked for it. Add `steps` to the profile schema
        (`_clean_steps`, 1–100, 0 = server default), use it as the default
        when the model does not pass `steps` (per-call arg > profile `steps` >
        server default), show it in the profile listing (`steps: 8`), and add
        the input in `SettingsModal.jsx` next to sampler/scheduler. The model
        can already pass `steps` per call from chat ("8 steps").
      - **B. sd-server model awareness (the 503 `model_not_loaded`).** The
        orchestrator never asks the diffusion server what model is loaded, so
        a fresh sd-server answers `HTTP 503 {"code":"model_not_loaded",
        "error":"No current model is configured"}` until the user generates
        once in the sd-server WebUI (which loads `z-image-turbo`). There is
        NO separate sd-server engine option in Su1ra — the engine picker's
        `image & video engines` section has only `openai_images` (the one
        adapter), `a1111`, `comfy` (`EngineIntro.jsx:50-81`), and
        `backend/diffusion.py` has no sd-server-specific code; so switching
        cards would not change the result.
        What sd-server exposes (verified live on `:8368`):
        - `GET /v1/models` → `{"data":[{"id":"sd-cpp-local"}]}` — placeholder,
          not the real model.
        - `GET /sdcpp/v1/models/status` → `recipe: z-image-turbo`,
          `models: {diffusion_model: diffusion_models/z-image-turbo-Q4_K_M.gguf,
          llm: text_encoders/Qwen3-4B-Q4_K_M.gguf,
          vae: vae/diffusion_pytorch_model.safetensors}`, `state: configured`.
        - `GET /sdcpp/v1/recipes` → 108 recipes with `defaults` (e.g.
          `z-image-turbo`: steps 9, cfg 1, euler, 1024×1024) and `slots`.
        Fix: on each `generate_image` call (or once per turn), probe
        `{base}/sdcpp/v1/models/status` — if `state` is not configured, return
        a clear "no model loaded — load one in the diffusion server" instead
        of a raw 503; if configured, include the recipe + its `defaults` in
        the tool result / profile listing so the orchestrator knows which
        model is live and what steps/cfg/sampler it wants. That also lets the
        model pick sensible settings without the user naming them. Keep the
        probe best-effort (a non-sd-server 404 must not break generation).
      - **C. One image per request (optional).** The model sometimes makes two
        `generate_image` calls in one turn with two prompts ("a cute cat,
        adorable, high detail…" and "a cute cat") — its own choice, not a
        retry (the fallback text only fires on failure). Tighten the guidance
        to "one call per request unless the user asks for variants" if wanted.
      - **Grounding:** `backend/diffusion.py` (`_clean_sampler`/
        `_clean_scheduler` pattern for `_clean_steps`, `generate_image`
        payload build, `probe`/`_probe_detail` for the status probe),
        `agent_loop._generate_image` (arg parsing, `[image ok]` header),
        `main.py` tool schema + casual guidance, `SettingsModal.jsx`
        diffusion profile row, `EngineIntro.jsx` `DIFFUSION_ENGINES`.
      - **Status (2026-12-29):** not started; the `steps` field was requested
        in chat and the model-awareness probe was proposed in the same turn.
- [ ] **Context conservation: auto AGENTS.md summary + 99% fork (proposed
      2026-12-29, NOT started).** To conserve context, the AI automatically
      creates an `AGENTS.md` (in the conversation's workspace/project dir) and
      keeps a very compact summary of the conversation context there. When the
      context window reaches ~99% full, a prompt tells the user the context is
      full and offers to **fork this chat into a new chat**; the fork uses the
      `AGENTS.md` summary as its context reference (plus the fork's own fresh
      window). More to discuss later — this entry is the agreed seed.
      - **Grounding:** context-length tracking = `context_length` in the chat
        handler (`main.py`), `build_history` + `THINK_STRIP_RE` (history
        assembly), `/api/model/ctx` + `server_context`/`max_context`
        (`launch_profiles`/`registry`); per-chat `conversations.code_mode`,
        `system_prompt`, `provider` pinning (`store.py`); workspace root +
        `active_project` (`workspace.py`, settings `workspace_root`/
        `active_project`); chat fork = new conversation row + copied messages
        (no fork route exists yet); the build directive already tells the
        model about `AGENTS.md`-style project files.
      - **Decisions (agreed 2026-12-29):**
        - **Casual gets fork too** — both modes.
        - **Fork seeding = summary only** (no copied messages; the AGENTS.md
          summary already covers the previous turns).
        - **Writers = both**: a model-driven `save_context` tool (the model
          updates AGENTS.md when it learns something durable) + a
          backend-forced summary turn at fork time (guarantees a fresh
          summary even if the model never wrote one).
        - **Thresholds**: soft warning at **80%**, forced-fork prompt at
          **99%** (settings `context_warn_pct` default 0.80,
          `context_fork_pct` default 0.99).
        - **Summary location**: build mode → `<workspace_root>/<active_project>/AGENTS.md`
          (the working dir's repository; the model may add it to
          `.gitignore`). Casual → per-conversation file
          `DATA_DIR/summaries/<conversation_id>.md` (no workspace/project
          exists in casual; the file is private to the chat and read back
          only for that chat's fork).
        - **Measurement**: real `stats.prompt_tokens` from the engine's last
          round (fallback char/4 estimate when the server reports no usage)
          vs effective window = `min(server_context, max_context)` (or the
          chat's `context_length` when set).
        - **Fork mechanics**: `POST /api/conversations/{id}/fork` → new
          conversation row (same `code_mode`, model, provider pin,
          system_prompt) seeded with the AGENTS.md summary as a
          system-prompt addendum (not a fake user message); old chat keeps
          its history and gets `forked_to` (optional column) so `/chats`
          can show "→ forked". No attachment copy in v1.
        - **Events**: new NDJSON `context_warn {used, limit, pct, level}`
          (`level: warn|fork`) emitted after a completed round; frontend
          banner with `[ fork ]` / `[ dismiss ]`; once per conversation
          until the user acts.
      - **Implementation steps (planned):**
        1. `backend/context_summary.py` (new): AGENTS.md template, path
           resolution (project dir vs `DATA_DIR/summaries/<id>.md`), read/
           write, `summarize_conversation(...)` (one non-streaming engine
           call → compact summary), `inject_summary(sys_prompt, text)`.
        2. `backend/store.py`: `forked_to` column on conversations (migration),
           `fork_conversation(...)` helper.
        3. `backend/main.py`: `save_context` tool schema + registry row
           (everywhere tier, `can_disable` True) + `execute_tool` branch
           (`agent_loop.py`); context-usage check after each round →
           `context_warn` event; `POST /api/conversations/{id}/fork`;
           settings `context_warn_pct` / `context_fork_pct`; build directive
           note ("keep AGENTS.md current"); casual guidance names
           `save_context` when armed.
        4. `frontend/src/App.jsx` + `ChatView.jsx`: handle `context_warn`
           event → banner (80% hint / 99% fork prompt) with `[ fork ]` /
           `[ dismiss ]`; fork switches to the new chat; `/chats` shows the
           forked marker.
        5. Harness `report/report/repro-context-fork.py` (temp APPDATA):
           template/path resolution, save_context tool e2e, threshold
           events (warn/fork), fork route (row + summary addendum + old
           chat `forked_to`), casual vs build summary location, settings
           422s.
        6. Docs: AGENTS.md section + session-log entry.
      - **Status (2026-12-29):** design agreed; implementation BUILT
        (steps 1-6; harness `repro-context-fork.py` 76 PASS). Not committed.
- [x] **VRAM-aware orchestrator eviction around diffusion/sub-agent calls
      (proposed 2026-12-29; BUILT 2026-12-29, uncommitted —
      `backend/vram.py`, `evict_orchestrator` + `vram_budget_mb` settings,
      profile `vram_mb`, `repro-vram-evict.py` 0 FAIL; see session-log.
      Vision-aware tool result deferred; image_start/image_done events BUILT
      2026-12-29).** The orchestrator model can be
      evicted from VRAM (and, with `--no-mmap`, from RAM) so a local diffusion
      server can occupy the volume; the tool loop already resumes the
      orchestrator on the next engine call (the tool result is appended to
      `working` and the loop calls the engine again → auto-reload), so no
      prompt-file/script hack is needed. Add `evict_orchestrator:
      auto|always|never` (default `auto` with a VRAM budget setting) and an
      optional `vram_mb` on diffusion profiles; evict before
      `_generate_image` (and `run_subagent` when the sub-agent engine is the
      same local server), skip for remote/cloud profiles. Vision-aware tool
      result: include the image in the tool result only when the orchestrator
      has an mmproj (`launch_profiles.detect_aux`). Optional:
      `image_start`/`image_done` events + a reload-time note in the tool row.
      - **Grounding:** `agent_loop.py` `run_tool_loop` (working history,
        round loop), `_generate_image` branch, `run_subagent` (nested loop,
        resolved engine); `POST /api/models/unload` (keep_alive: 0);
        `launch_profiles.py` GGUF sizes/`detect_aux`/`--no-mmap` flag;
        settings PATCH pattern for the new toggle.
- [ ] **Diffusion server integration (proposed 2026-12-28; Phase 0 BUILT
      2026-12-28, uncommitted — `backend/diffusion.py`, `diffusion_profiles`,
      `generate_image`, ImageBlock, `repro-diffusion.py` 120 checks; see
      session-log). Phases 1-3 remain.** A
      `generate_image` tool that calls a user-configured diffusion server —
      same pattern as subagents (profile settings → tool description injection
      → tool branch → streamed events → chat card). Local image generation
      without leaving the app: the model writes the prompt, the server renders.
      - **Grounding:** tool plumbing = `backend/tool_registry.py` rows +
        `agent_loop.execute_tool` if/elif + `run_tool_loop` events;
        `call_subagent` is the template (schema `main.py:530`, profile helpers
        `agent_loop.py:396-512`, settings PATCH `main.py:2086-2105`,
        SettingsModal section `SettingsModal.jsx:770+`). Image attachments:
        `store.py:80` attachments table, `DATA_DIR/attachments`, `main.py:1370`
        `_store_attachment` (20 MB cap `MAX_IMAGE_BYTES` `main.py:943`),
        `GET /api/attachments/{id}` `main.py:1544`, cart base64 images
        `main.py:1166-1173`. Chat rendering: `ChatView.jsx:272`
        `<img src=/api/attachments/{id}>`, react-markdown + remark-gfm
        `ChatView.jsx:392`, `ToolOutputBlock` `ChatView.jsx:78`,
        `SubagentBlock` prefix `[subagent · `. Workspace: `workspace.py`
        `resolve()`/`project_dir()`, `write()` is text-only (no binary path),
        `build_pptx` accepts an image path `main.py:604`. External-service
        patterns: `engines/openai_compat.py` httpx, `websearch.py:144`
        `_ssrf_check`, `launch_profiles.py` spawn/pidfile/kill-on-close.
      - **Gap (build-mode preview):** `ArtifactPane.jsx:300` previews HTML via
        `<iframe srcDoc>` — no base URL and no route serves raw workspace
        files (only `/api/workspace/read` JSON text), so
        `<img src="assets/hero.png">` will not load in the preview. Fix:
        `GET /api/workspace/raw?path=` (FileResponse, `workspace.resolve` +
        image-mime allowlist) + inject `<base href>` or rewrite relative srcs
        in `refreshFilePreview` (`App.jsx:1855`). Prerequisite for the
        build-mode payoff.
      - **Tool:** `generate_image(prompt, negative_prompt?, width?, height?,
        steps?, cfg?, seed?, profile?, reference?, strength?, mask?,
        save_to?)` — tier everywhere, `can_disable` True. `edit_image` later
        or folded into `generate_image` via reference+strength.
        `generate_video` same shape with a video profile kind, minute-scale
        timeouts (Phase 2/3).
      - **Profiles:** setting `diffusion_profiles` = [{label, kind, base_url,
        model?, workflow?, api_key?, description?}], validated in
        `clean_diffusion_profiles`, injected into the tool description via
        `inject_diffusion_profiles` (pattern `agent_loop.py:499`); `profile`
        arg case-insensitive with a teaching error listing labels. kind ∈
        `openai_images | a1111 | comfy` (custom HTTP-template kind later).
      - **Adapters** (`backend/diffusion.py`, new): `openai_images` = POST
        `{base_url}/images/generations` (prompt, size, n=1,
        response_format=b64_json) decode → bytes (LocalAI, SwarmUI OpenAI
        endpoint, ComfyUI API nodes, proxies); `a1111` = POST
        `/sdapi/v1/txt2img|img2img|inpaint` (base64 in/out; A1111/Forge/
        SD.Next); `comfy` = POST `/prompt` workflow JSON → poll
        `/history/{id}` → GET `/view` (defer). Start with openai_images +
        a1111.
      - **Events:** reuse `tool_start`/`tool`; `image_start`/`image_done`
        BUILT 2026-12-29 for a spinner during 30s–5min generation
        (`ctx.events` queue drained live by `run_tool_loop`). Result string:
        `[image ok] assets/hero.png · 1024x1024 · 18s · seed 1234` + markdown
        `![hero](/api/attachments/12)` (casual). Never base64 multi-MB into
        the tool result.
      - **Saving (depends on situation):** casual chat → `_store_attachment(
        conversation_id, "generated-<n>.png", "image/png", bytes)` →
        `DATA_DIR/attachments`, kind=image; chat shows via
        `/api/attachments/{id}`; the model references `[image N]` and passes
        it back as `reference` for edits. Build mode/project →
        `workspace.resolve(save_to or f"assets/generated-{n}.png")` via a new
        `workspace.write_bytes()` helper (safe_join + size cap) so the model
        references `assets/hero.png` in HTML/CSS and `build_pptx` embeds it;
        ALSO attach a copy to the conversation. Default rule: build mode +
        active project → workspace `assets/` (+ attach); otherwise attachment
        only; `save_to` overrides. Naming `generated-<n>` with collision
        suffix; no delete tool (user deletes via editor pane
        `/api/editor/delete` `main.py:3234`).
      - **Editing:** `reference` resolves to an attachment id
        (`store.get_attachment` → path) or a workspace-relative path
        (`workspace.resolve`) — the only file-read surface, never an
        arbitrary path. Chain: generate → "darker" →
        `generate_image(reference="image 3", strength=0.4, prompt=...)`.
        `mask` same shape.
      - **Frontend:** inline markdown `![](/api/attachments/{id})` renders
        via react-markdown; add an `img` component override in
        `ChatView.jsx:392` for click-to-open-in-artifact-pane + download.
        `ImageBlock` (like `SubagentBlock`, keyed on the `[image ok]`
        prefix): thumbnail + prompt + seed + `[ open ]` / `[ download ]` /
        `[ use as reference ]`. Build mode: once `/api/workspace/raw` +
        base-href exist, the HTML preview shows the image;
        `refreshFilePreview` already opens `.html` on `ws_write`
        (`App.jsx:1536`). Optional later: per-chat images gallery strip.
      - **Safety/limits:** no model-supplied URL — only the profile
        `base_url` (user-configured; an SSRF guard would block localhost,
        which is the normal case); validate http(s) like `_clean_base_url`
        (`agent_loop.py:396`). Timeouts per kind (openai/a1111 ~180s,
        comfy/video 300–600s), cancellable via abort signal, poll with
        backoff. Disk guard: reuse the puller free-space check; cap output
        bytes (20 MB, `MAX_IMAGE_BYTES`). Prompt length cap, steps/size
        clamps (64–2048, steps 1–100). Tool result small (path + dims + seed,
        never base64). Reference/mask reads restricted to attachments +
        workspace boundary. `can_disable` True.
      - **Phases:** 0 (~1 day, **BUILT 2026-12-28** — `diffusion_profiles`
        setting + validation + SettingsModal section, `backend/diffusion.py`
        openai_images adapter, `generate_image` tool (registry row + schema +
        execute_tool branch + inject profiles), save-to-attachment (linked to
        the tool row, `[image N]`), inline markdown render + ImageBlock;
        harness `repro-diffusion.py` 94 checks; verified against a stub HTTP
        server only — no real diffusion server tested yet; see session-log).
        1 (~1 day):
        a1111 adapter, reference/strength/mask (img2img/inpaint),
        `workspace.write_bytes` + `save_to`, `/api/workspace/raw` + preview
        base-href, build-mode auto-save to `assets/` + attach, `build_pptx`
        image use. 2 (~1–2 days): comfy workflow adapter (workflow templates
        per profile), `generate_video` (same shape, long timeout + progress
        events), gallery strip. 3: editing UX (pick a chat image as
        reference, mask drawing), custom HTTP-template profile kind.
        **MVP = Phase 0 + Phase 1**; defer ComfyUI workflows, video,
        mask-drawing UI.
- [ ] **Extensions manager — Phases 1-4 (proposed 2026-12-28; Phase 0 BUILT
      2026-12-28, commit `82f7c64`, installer `3074cba` — `tool_registry.py`,
      `disabled_tools`, Built-ins tab live; see session-log).** One
      `ExtensionsModal.jsx` window — reachable from Settings and a new `/ext`
      command — instead of more fields in SettingsModal. Remaining tabs:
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
      - **Openness:** files, not DB rows, in `DATA_DIR/extensions/`; hot
        reload; import/export with a trust prompt; per-mode/per-chat scoping;
        an empty dir = today's behavior exactly.
      - **Risks:** custom tools + stdio MCP = arbitrary code execution (trust
        step, sandbox default, host behind approval, show the exact command);
        prompt injection from MCP descriptions/results; context bloat (token
        estimate per server/tool); Windows process leaks (Job Object /
        pidfile); the frozen app's python must come from
        `runner.python_exe()`.
      - **Phases:** 1 — custom tools (~1-2 days); 2 — MCP client, stdio then
        HTTP/SSE (~2-3 days); 3 — skills packs + `/skill` (~1 day); 4 —
        import/export, per-chat scoping, approval prompts (~1-2 days).
        Non-tool feature toggles (listing note, auto-title, sysmon, /web,
        editor, update check) still to do.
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
        picker, no feature toggles (the startup flags box now covers free-form
        launch flags per engine; its own UI owns loading).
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

## Next up (discussed 2026-12-10, not started)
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
      richer launch-profile form (gpu layers, parallel slots, log pane — the
      startup flags box landed 2026-12-28 covers free-form flags per engine)
- [ ] README screenshots: still 2026-10-06 era — casual chat + build mode +
      the new engine picker/launch buttons deserve fresh ones

## Updates without a full re-download (discussed 2026-12-19; A done, C/D not started)

Two separate problems: (1) NOTIFICATION that a new version exists (cheap),
(2) DELIVERY of the new bytes (expensive). Notification (A) shipped
2026-12-19 (commit `277af4c` + build-stamp rebuilds `8c73c4a`; see
session-log). Delivery options still open:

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

**Recommendation:** (1) done — `APP_VERSION` + `/api/update/check` + banner;
(2) next — wire Velopack into `build-windows.bat` so the banner's update button
does a delta + restart; (3) never — hand-rolled diff updater or MSIX. Inno
Setup built-ins were considered and skipped (limited, worse UX than the banner).

**Prerequisite:** the version is duplicated in three places
(`frontend/package.json`, `App.jsx` brand-ver, `packaging/su1ra.iss`) and they
drifted — that is why the installer was stale at 0.3.2. An update checker needs
one source of truth (`APP_VERSION` in `main.py` or a root `version.txt`, stamped
into `su1ra.iss` and the frontend by the build script).

## v2 ideas (discussed, unapproved)
- [ ] Browser pane: track in-iframe navigation (links clicked INSIDE a page) so summarize uses the page actually shown
- [ ] Browser pane: "ask about this page" from chat (pane URL as context), not just the button
- [ ] In-chat allow/disallow approval popup for out-of-bounds ops (pausable agentic loop)
- [ ] `/mkdir` scaffolding contents (bare folder vs starter files)
- [ ] History-stripping of superseded artifacts (context savings on long revision chains)
- [ ] Preview slide/scroll-state preservation across reloads
- [ ] GitHub releases: **v0.3.3** (+ optional v0.2.0 fallback) — the Windows installer is REBUILT (2026-12-28, commit `3074cba`, Extensions manager Phase 0, still v0.3.3); remaining: upload the new exe to the release + checksums + terminal-styled landing page wired to `releases/latest/download/Su1ra-setup-x64.exe`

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
