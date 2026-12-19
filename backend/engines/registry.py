"""Maps the `provider` setting to an engine instance.

`provider` (not `engine` — that key is the Ollama device selector
auto|cpu|gpu, see ollama.engine_env + repro-engine-switches.py) chooses
WHICH SERVER Su1ra talks to:

  ollama        -> OllamaNative  (default; existing behavior, unchanged)
  openai_compat -> OpenAICompat   (any /v1 server: llama.cpp, LM Studio,
                                   vLLM, SGLang, Strata/PolyStrata, ...)

Instances are cached per (provider, base_url, key) so capability probes and
model lists survive across requests. Per-chat columns (conversations.provider
/ provider_base_url, nullable) override the global when set — NULL means
"follow the global setting", which keeps existing chats on their engine.
"""

import ollama
from store import get_setting

from .ollama_native import OllamaNative
from .openai_compat import OpenAICompat

_cache = {}


def reset_cache():
    """Drop cached engine instances (settings that live on the instance —
    e.g. compat_max_tokens — must take effect on the next request)."""
    _cache.clear()


def _settings_engine():
    provider = (get_setting("provider") or "ollama").strip().lower()
    if provider == "openai_compat":
        base = get_setting("compat_base_url") or "http://127.0.0.1:8080/v1"
        key = get_setting("compat_api_key") or ""
        max_tokens = int(get_setting("compat_max_tokens") or 0)
        return provider, base, key, max_tokens
    return "ollama", ollama.DEFAULT_URL, "", 0


def get_engine(provider=None, base_url=None, api_key=None):
    """Built engine for the given override (None = read global settings)."""
    if provider is None and base_url is None and api_key is None:
        provider, base, key, max_tokens = _settings_engine()
        cache_key = (provider, base, key)
        eng = _cache.get(cache_key)
        if eng is None:
            if provider == "openai_compat":
                eng = OpenAICompat(base, api_key=key, max_tokens_default=max_tokens)
            else:
                eng = OllamaNative()
            _cache[cache_key] = eng
        elif provider == "openai_compat" and eng.max_tokens_default != max_tokens:
            # the cap is a live setting — a cached engine must not keep a
            # stale value (the 512 cap survived a settings change this way)
            eng.max_tokens_default = max_tokens
        return eng
    provider = (provider or "ollama").strip().lower()
    if provider == "openai_compat":
        return OpenAICompat(base_url or "http://127.0.0.1:8080/v1", api_key=api_key or "")
    return OllamaNative()


def engine_for_conversation(conversation):
    """Per-chat engine: the chat's stored provider/base_url when set
    (provider_base_url is stored WITHOUT the api key — keys are global).
    A chat matching the global config reuses the cached instance so the
    capability probe cache survives turns."""
    if conversation:
        provider = conversation.get("provider")
        base = conversation.get("provider_base_url")
        if provider and provider != "ollama":
            g_provider, g_base, _g_key, _g_max = _settings_engine()
            if provider == g_provider and (base or "") == g_base:
                return get_engine()
            return get_engine(provider=provider, base_url=base)
    return get_engine()
