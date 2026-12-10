# su1ra: Multi-Backend Engine Support

> **2026-12-10: IMPLEMENTED as v0.3.3** (superseded in detail by v2 below).
> See the v2 header note, the session-log entry of that date, and fplan.md.
> This v1 doc is kept as the original brief.

## Context

su1ra is a local AI chat harness: a CLI-style console UI with streaming replies, `// thinking` blocks, per-reply stats, a built-in Python IDE, sandboxed tool calls, and HTML artifact previews.

- **Stack:** FastAPI backend (`backend/`), React + Vite frontend (`frontend/`), desktop wrapper (`desktop.py`), SQLite at `~/.local/share/su1ra/`.
- **Current state:** the backend talks only to a local Ollama server at `localhost:11434`, using Ollama's native API.
- **Problem:** Ollama lags behind upstream llama.cpp. Newer architectures, such as `inkling2_loop`, fail to load there, and users need to run llama.cpp, LM Studio, or other servers directly.

## Goal

Make the engine pluggable so su1ra works with any local backend that exposes an OpenAI-compatible chat API, and keep Ollama's native path working:

- Ollama (native `/api/*`, and its `/v1` endpoint)
- llama.cpp `llama-server`
- LM Studio
- vLLM / SGLang
- Any other OpenAI-compatible server (for example, "strata", once its API is confirmed)

## Non-goals

- Do not change the frontend's visual design or command set.
- Do not add model download or conversion. Users load models in their own server.
- Do not change the sandboxed tool-execution behavior.
- Do not remove the native Ollama path.

## Required design

### 1. Backend interface

Create `backend/engines/base.py` with an abstract class (or Protocol) that every engine implements:

- `name: str`
- `base_url: str`
- `list_models() -> list[ModelInfo]`
- `stream_chat(messages, options, tools=None) -> AsyncIterator[ChatChunk]`
- `capabilities(model_id) -> Capabilities` (at least: `tools: bool`, `thinking: bool`, `vision: bool`)
- `health() -> bool` (used by "test connection")
- `unload()` / `start()` (optional; no-op where the server is user-managed)

Define `ModelInfo`, `ChatChunk` (`content`, `thinking`, `tool_calls`, `done`, `usage`), and `Capabilities` as plain dataclasses or Pydantic models in the same module.

### 2. Engines

- `engines/openai_compat.py`: one implementation for any OpenAI-compatible server. It takes `base_url` and an optional `api_key`, and calls `/v1/models` and `/v1/chat/completions` with streaming.
- `engines/ollama_native.py`: the existing Ollama implementation, moved behind the interface. Keep its current behavior and stats.
- `engines/registry.py`: maps a config `engine` key to a class and builds instances from settings.

Ollama's `/v1` endpoint may be used through `openai_compat`, but keep the native engine as the default for Ollama so current behavior does not change.

### 3. Settings

Persist in the existing settings store:

- `engine`: `ollama` | `openai_compat`
- `base_url`: for example `http://127.0.0.1:8080/v1` for llama.cpp, `http://localhost:1234/v1` for LM Studio, `http://localhost:11434` for Ollama native
- `api_key`: optional, stored locally, never logged
- `selected_model`: optional, per engine

Expose these in the existing `/settings` modal with a "Test connection" button that calls `health()` and `list_models()`.

### 4. Normalization

- **Thinking:** map each server's reasoning field (`reasoning_content`, `reasoning`, or inline `<think>` tags) into the same `ChatChunk.thinking` field. The frontend renders only that.
- **Stats:** map each backend's timings and token counts into one stats shape. Where a field is missing, show "n/a" rather than zero.
- **Tool calls:** keep the OpenAI tool schema. Only send `tools` when `capabilities(model).tools` is true. If a model returns tool-call text instead of structured calls, fall back to the existing parser, if one exists.
- **Errors:** surface connection refused, 404 on the model, and malformed-stream errors to the console UI with the engine name and URL.

### 5. Chat storage

Store the engine name and model id on each chat, so reopening a chat uses the same backend. Existing chats default to `ollama`.

## Files to read first

- `backend/` entry point and routers
- Current Ollama client code (wherever `/api/chat` is called)
- Settings model and persistence
- Chat model and message schema
- Stats formatting in the frontend
- `/eject` and `/connect` handlers, which need per-engine behavior

## Acceptance criteria

1. With `engine=ollama`, chat, thinking, stats, and tool calls behave exactly as before.
2. With `engine=openai_compat` pointed at `llama-server -m <gguf> --jinja --port 8080`, chat streams, thinking blocks render, and "Test connection" lists the loaded model.
3. The same adapter works with LM Studio's `/v1` endpoint, unchanged.
4. Switching engines in settings does not break existing chats.
5. A stopped or misconfigured server shows a clear error in the console, not a hang.
6. API keys never appear in logs or exported chats.

## Tests

- Unit tests for the normalization of each backend's stream chunks, using recorded fixtures.
- An integration test against a mock OpenAI-compatible server that streams chunks, including a reasoning field and a tool call.
- Manual check against a real `llama-server` and a real Ollama instance.

## Deliverables

- The engine interface and two engines (`ollama_native`, `openai_compat`) plus the registry.
- Settings UI changes and the connection test.
- Tests for the normalization layer.
- A short `ENGINES.md` describing how to add a new engine in one file.

## Open questions

- What is "strata"? If it's a native API rather than OpenAI-compatible, it needs its own engine file. Confirm its endpoint and streaming format before implementing.
- Should the model list come from the server only, or also allow a manual model id?

Ask before changing any behavior not listed here.
