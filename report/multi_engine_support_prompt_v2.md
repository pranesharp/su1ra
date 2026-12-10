# su1ra: Multi-Engine Support (v2: adds Strata / PolyStrata and GTX 16 targets)

> **2026-12-10: IMPLEMENTED — shipped in v0.3.3, commit `70a0339`.** This was
> the spec of record for the session; read it together with the session-log
> entry "Su1ra work session — 2026-12-10" for what shipped and the deltas:
> settings key is `provider` (NOT `engine` — that key was already the Ollama
> device selector; deliberate documented deviation); launch profiles shipped
> AHEAD of phase 2 (user pulled them forward); `/term` (user shell pane, NOT
> model-driven) and casual tool tiers (read_document + sandboxed
> run_python/run_shell everywhere; ws_*/builders build-only) were added
> beyond the spec. Phase-2 remainder still open: anthropic-compat, per-engine
> extras panels, richer launch-profile form. Full account: session-log +
> fplan.md.

## Context

su1ra is a local AI chat harness: a CLI-style console UI with streaming replies, `// thinking` blocks, per-reply stats, a built-in Python IDE, sandboxed tool calls, and HTML artifact previews.

- **Stack:** FastAPI backend (`backend/`), React + Vite frontend (`frontend/`), desktop wrapper (`desktop.py`), SQLite at `~/.local/share/su1ra/`.
- **Current state:** the backend talks only to a local Ollama server (`localhost:11434`) through Ollama's native API.
- **Problem:** Ollama's bundled llama.cpp lags upstream, so new architectures (for example `inkling2_loop`) fail to load, and Ollama's PC support for some models is missing. Users also want engines built for low-VRAM and MoE workloads (Strata, PolyStrata) and plain llama.cpp / LM Studio.

## Goal

Make the engine layer pluggable so su1ra works with any local server that exposes an OpenAI-compatible chat API, and keep the native Ollama path working. One adapter should cover most engines. Add a second adapter only where it earns its keep.

## Non-goals

- No changes to the frontend look or the command set, apart from the engine settings.
- No model downloading, conversion, or quantizing inside su1ra.
- No changes to sandboxed tool execution.
- No removal of the native Ollama path.
- Do not try to launch or manage GPU engines in the first version (see "Phase 2").

## Target hardware (drives the design)

- **GTX 16 series (Turing, compute capability 7.5):** 4 GB (GTX 1650) or 6 GB (GTX 1660 / 1660 Super / 1660 Ti), no tensor cores, no FP8 or NVFP4. Possibly several cards.
- **Vulkan GPUs with ~16 GB system RAM** (the user's other machine).
- Implication: su1ra must never assume a specific engine, quant type, or GPU. All hardware-specific work happens in the engine. su1ra only connects, lists models, streams chat, and reports what it saw.

## Engines to support

| Engine | How su1ra connects | Notes |
|---|---|---|
| Ollama | native adapter (default) or `/v1` | existing behavior must not change |
| llama.cpp `llama-server` | OpenAI-compatible | serves one model; use `--jinja` for chat templates |
| LM Studio | OpenAI-compatible, `http://localhost:1234/v1` | |
| vLLM / SGLang | OpenAI-compatible | |
| Strata (Niko1221) | OpenAI-compatible | MoE engine for consumer NVIDIA/AMD GPUs; also exposes an Anthropic-compatible API; typical base URL `http://127.0.0.1:8080/v1`, and a containerized setup (Harbor) uses port 35120 and a required API key |
| PolyStrata (VecSzn, built on Strata) | OpenAI-compatible | MIT licensed; runs Strata's engine for Qwen3.8-Flash-Next and a second engine, `strata-poly`, for other MoE models (including Inkling 2 Mini, Gemma 4 26B-A4B, Qwen3.6-35B-A3B). Exposes OpenAI- and Anthropic-compatible APIs on localhost. |
| tqLLM (`tqserve`) | OpenAI-compatible | NVIDIA CUDA and Apple Metal; Vulkan backend is experimental |
| Any other OpenAI-compatible server | OpenAI-compatible | |

### PolyStrata / Strata specifics the adapter must tolerate

- Concurrency is slot-based (`--parallel N`, continuous batching). Treat HTTP 429 or 503 as retryable with backoff, and show "engine busy" in the console rather than failing.
- An API key may be required. Support a `Bearer` key, store it locally, and never log it.
- Model names are aliases chosen by the server (for example `inkling-2-mini`). Always take the model id from `/v1/models`. Do not hardcode names.
- Strata-family engines may serve `.strata` packs or GGUFs depending on the fork. su1ra does not care. It only sees the served model id.
- Some builds support vision through a separate projector or file. Detect vision by capability probe, not by assumption.
- **Unverified:** whether PolyStrata's engines run on Turing (sm_75) cards without tensor cores. Strata's documentation targets recent NVIDIA and AMD GPUs, with some models needing 12 GB or more. Do not assume it works on GTX 16. The harness must work the same with llama.cpp or Ollama on those cards.

## Required design

### 1. Backend interface

Create `backend/engines/base.py` with an abstract class (or Protocol):

- `name: str`, `base_url: str`
- `list_models() -> list[ModelInfo]`
- `stream_chat(messages, options, tools=None) -> AsyncIterator[ChatChunk]`
- `capabilities(model_id) -> Capabilities` (`tools`, `thinking`, `vision`, `max_context` if known)
- `health() -> HealthResult` (reachable, auth OK, model list non-empty, latency)
- `start()` / `unload()`: optional, no-ops where the server is user-managed

Define `ModelInfo`, `ChatChunk` (`content`, `thinking`, `tool_calls`, `done`, `usage`, `timings`), `Capabilities`, and `HealthResult` as dataclasses or Pydantic models.

### 2. Adapters

- `engines/ollama_native.py`: current Ollama behavior moved behind the interface, unchanged.
- `engines/openai_compat.py`: one implementation for every OpenAI-compatible server (llama.cpp, LM Studio, vLLM, SGLang, Strata, PolyStrata, tqLLM, Ollama `/v1`). Inputs: `base_url`, optional `api_key`, optional extra headers.
- `engines/registry.py`: maps the config key to a class.
- **Optional (phase 2):** `engines/anthropic_compat.py` for engines that expose an Anthropic-style API. Only add it if a real need appears, since the OpenAI adapter already covers Strata and PolyStrata.

### 3. Capability probing

On "Test connection" and on first use of a model:

1. `GET /v1/models` (Ollama native: `/api/tags`). Record ids.
2. Send a tiny streaming chat (`max_tokens` around 16) and record which fields appear: `content`, `reasoning_content` or `reasoning`, `tool_calls`, `usage`, `timings`.
3. Store the detected flags per engine and model. Let the user override any flag in settings.

Do not hardcode per-engine behavior when a probe can detect it.

### 4. Settings (persisted, shown in `/settings`)

- `engine`: `ollama` | `openai_compat`
- `base_url`, `api_key` (optional), `extra_headers` (optional)
- `selected_model` per engine
- `request_timeout`, `max_tokens` default, and a global stop button that cancels the stream and closes the connection
- Presets: one-click fill of the base URL for common engines (llama.cpp `http://127.0.0.1:8080/v1`, LM Studio `http://localhost:1234/v1`, Ollama `http://localhost:11434`, Strata/PolyStrata `http://127.0.0.1:8080/v1`). Presets are only defaults. Users can edit them.

### 5. Normalization

- **Thinking:** map `reasoning_content`, `reasoning`, and inline `<think>` tags into `ChatChunk.thinking`. The frontend only renders that field.
- **Stats:** map each engine's timings and `usage` into one stats shape. Show "n/a" for missing fields, never zero.
- **Tool calls:** keep the OpenAI tool schema. Only send `tools` when the probe says the model supports them.
- **Runaway generation:** some looped or reasoning models can think endlessly. Always send a `max_tokens` cap from settings, and make the stop button always work.
- **Errors:** show connection refused, 401/403, 404 (unknown model), 429/503 (busy), and malformed-stream errors in the console with the engine name and URL.

### 6. Chat storage

Store `engine`, `base_url` (without the key), and `model_id` on each chat. Existing chats default to `ollama` with their current model.

## Phase 2 (only after phase 1 ships)

- An optional "launch profile" per engine (command, args, working directory) so `/connect` can start `llama-server`, Strata, or PolyStrata. Default is connect-only.
- `/eject` stops only processes su1ra started.
- Hardware hints in the UI: warn when a chosen model's file size exceeds detected VRAM or RAM, without blocking.

## Files to read first

- `backend/` entry point and routers
- Current Ollama client code (wherever `/api/chat` and `/api/tags` are called)
- Settings model and persistence
- Chat model and message schema
- Frontend stats formatting and thinking-block rendering
- `/eject` and `/connect` handlers

## Acceptance criteria

1. With `engine=ollama`, chat, thinking, stats, and tool calls behave exactly as before.
2. With `engine=openai_compat` against `llama-server -m <gguf> --jinja --port 8080`, chat streams, thinking renders, and "Test connection" lists the loaded model.
3. The same adapter works unchanged against LM Studio.
4. The same adapter works against Strata or PolyStrata when one is available. Document the exact base URL, API-key behavior, and model id format you observe.
5. A busy engine (429/503) retries with backoff and shows "engine busy". A stopped engine shows a clear error, not a hang.
6. Switching engines does not break existing chats.
7. API keys never appear in logs, exports, or error messages.
8. No code path assumes a GPU vendor, quant type, or VRAM size.

## Tests

- Unit tests for chunk normalization using recorded fixtures from each engine family (Ollama native, llama.cpp, LM Studio, a Strata-style server).
- An integration test against a mock OpenAI-compatible server that streams `reasoning_content`, a tool call, and returns 429 once.
- A test that a missing `usage` or `timings` field renders "n/a".
- Manual checks against a real `llama-server` and a real Ollama. Record results for Strata/PolyStrata if you can run them.

## Deliverables

- Engine interface, `ollama_native`, `openai_compat`, and the registry.
- Settings UI with presets, API key, and "Test connection".
- Capability probe and its stored results.
- Normalization tests.
- `ENGINES.md` with:
  - how to add a new engine in one file,
  - a compatibility table (engine, base URL, auth, thinking field, tool support, notes), marking each row **verified** or **unverified**,
  - a short hardware guide: which engine to try first for GTX 16 (4 to 6 GB, no tensor cores) and for Vulkan with 16 GB RAM, clearly marking which suggestions were tested.

## Unverified or open items (resolve before relying on them)

1. Canonical PolyStrata repository and maintainer. Sources point to `vecszn/polystrata` and also to a SimplexAI fork. Confirm which one the user runs.
2. Whether Strata or PolyStrata supports Turing (compute capability 7.5, GTX 16) at all, and the minimum VRAM for the models the user wants.
3. Exact streaming field names for reasoning and tool calls on Strata/PolyStrata. The capability probe should settle this at runtime.
4. Whether `/v1/models` on Strata/PolyStrata lists the loaded model and its context length.
5. Which fork of Strata the user means by "Strata" (the Niko1221 engine, or a packaged variant).

## Working rules

- Read the existing code before changing anything. Keep diffs small and reversible.
- Ask before changing behavior not listed here.
- Do not add dependencies unless the standard library or the existing stack cannot do the job.
