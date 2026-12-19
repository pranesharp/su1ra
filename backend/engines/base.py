"""Engine abstraction: one interface, any local inference server.

The chunk contract for stream_chat is plain dicts (ChatChunk keys) — the
exact wire shape backend/main.py's tool loop already consumes:

  {"delta": str}                      text; thinking pre-wrapped in <think>...</think>
  {"tool_calls": [...]}               complete OpenAI-schema calls (args str or dict)
  {"stats": {...}}                    one stats shape (None = unknown, never fake 0)
  {"done": True, "eval_count": n}
  {"error": str}

Command verbs (pull/remove/start/stop/unload) default to NotSupportedError —
each engine implements only what it can; the console surfaces the standard
"no such command for this engine" line from that. Adding an engine that only
streams takes zero changes anywhere else.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import AsyncIterator, Optional, TypedDict


class NotSupportedError(Exception):
    def __init__(self, verb, engine_name):
        self.verb = verb
        self.engine_name = engine_name
        super().__init__(f"{verb} has no equivalent on {engine_name}")


class ModelInfo(TypedDict, total=False):
    id: str
    display_name: str
    size: Optional[int]
    details: dict


class Capabilities(TypedDict, total=False):
    tools: bool
    thinking: bool
    vision: bool
    max_context: int      # the model's TRAINED context window
    server_context: int   # the server's launch-time working context (llama.cpp -c)


class HealthResult(TypedDict, total=False):
    ok: bool
    reachable: bool
    auth_ok: bool
    models: list
    latency_ms: Optional[float]
    error: Optional[str]


class ChatChunk(TypedDict, total=False):
    delta: str
    tool_calls: list
    stats: dict
    done: bool
    eval_count: int
    error: str


@dataclass
class Engine(ABC):
    name: str = "base"
    base_url: str = ""
    api_key: str = ""

    # --- streaming (required) ---
    @abstractmethod
    def stream_chat(self, model, messages, system_prompt="", temperature=0.7,
                    num_ctx=0, tools=None, think=None, max_tokens=None) -> AsyncIterator[ChatChunk]:
        ...

    # --- discovery (required) ---
    @abstractmethod
    async def list_models(self) -> list[ModelInfo]:
        ...

    @abstractmethod
    async def capabilities(self, model_id: str, refresh: bool = False) -> Capabilities:
        ...

    @abstractmethod
    async def health(self) -> HealthResult:
        ...

    # --- lifecycle / management verbs (optional; default NotSupported) ---
    async def start(self):
        raise NotSupportedError("start", self.name)

    async def stop(self):
        raise NotSupportedError("stop", self.name)

    async def unload(self, model: str):
        raise NotSupportedError("unload", self.name)

    async def pull_model(self, name: str, progress=None):
        raise NotSupportedError("model pulling", self.name)

    async def remove_model(self, name: str):
        raise NotSupportedError("model removal", self.name)

    def verb_caps(self):
        """Which management verbs this engine supports — the frontend reads
        this (via /api/status) to annotate commands and hide dead controls;
        it never branches on the provider name."""
        return {"pull": False, "remove": False, "library": False, "start": False, "stop": False, "unload": False}

    def _auth_headers(self):
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
