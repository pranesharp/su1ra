"""The existing Ollama native client, behind the engine interface.

Pure delegation to ollama.py — behavior must not change at all (the module
owns the real implementations: streaming, stats, capability caches, spawned
server lifecycle).
"""

import httpx

import ollama

from .base import Engine, HealthResult, ModelInfo


class OllamaNative(Engine):
    def __init__(self):
        super().__init__(name="ollama", base_url=ollama.base_url())

    async def list_models(self):
        models = await ollama.list_models()
        return [
            ModelInfo(
                id=m["name"],
                display_name=m["name"],
                size=m.get("size"),
                details=m.get("details") or {},
            )
            for m in models
        ]

    async def capabilities(self, model_id: str, refresh: bool = False):
        tools = await ollama.model_supports_tools(model_id)
        vision = await ollama.model_supports_vision(model_id)
        thinking = await ollama.model_supports_think(model_id)
        ctx = await ollama.model_context_length(model_id)
        caps = {"tools": tools, "thinking": thinking, "vision": vision, "max_context": ctx}
        # /caps tools on|off overrides apply on the native path too (they
        # used to be read only by the openai_compat adapter)
        try:
            import json
            import store
            overrides = (json.loads(store.get_setting("cap_overrides") or "{}") or {}).get(model_id) or {}
            for k, v in overrides.items():
                if k in caps and v is not None:
                    caps[k] = v
        except Exception:
            pass
        return caps

    async def health(self):
        status = await ollama.server_status()
        return HealthResult(
            ok=bool(status.get("ok")),
            reachable=bool(status.get("ok")),
            auth_ok=True,
            models=[m["id"] for m in await self.list_models()],
            latency_ms=None,
            error=None if status.get("ok") else f"not reachable at {status.get('url')}",
        )

    def stream_chat(self, model, messages, system_prompt="", temperature=0.7,
                    num_ctx=0, tools=None, think=None, max_tokens=None):
        return ollama.stream_chat(
            model, messages, system_prompt, temperature, num_ctx,
            tools=tools, think=think, max_tokens=max_tokens or 0,
        )

    # lifecycle verbs — the ones Su1ra can genuinely perform on Ollama
    async def start(self):
        return await ollama.ensure_running()

    async def stop(self):
        return ollama.stop_spawned()

    async def unload(self, model):
        return await ollama.unload_model(model)

    async def remove_model(self, name):
        base = ollama.base_url()
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.delete(f"{base}/api/delete", json={"name": name})
                return resp.status_code == 200
        except Exception:
            return False

    # pull_model intentionally NOT overridden yet: Ollama supports pulls, but
    # the pull flow lives in puller.py + its NDJSON proxy route — wired to
    # this verb in the command-dispatch pass, not silently half-done here.

    def verb_caps(self):
        # Ollama is also a model MANAGER: everything is supported. `library`
        # = the ollama.com model search behind `/models get`.
        return {"pull": True, "remove": True, "library": True, "start": True, "stop": True, "unload": True}
