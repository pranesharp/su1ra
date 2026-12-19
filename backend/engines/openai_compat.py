"""One adapter for every OpenAI-compatible server (llama.cpp llama-server,
LM Studio, vLLM, SGLang, Strata/PolyStrata, tqLLM, Ollama's /v1, ...).

Speaks SSE /v1/chat/completions and normalizes into Su1ra's chunk contract
(see base.py):

- thinking: reasoning_content / reasoning deltas AND inline <think> tags all
  become the same <think>...</think> wrapped deltas the Ollama path emits, so
  the frontend renders them identically.
- tool calls: OpenAI wire format streams ARGUMENT FRAGMENTS (a JSON string,
  piece by piece, matched by index). Fragments are accumulated per index and
  yielded as COMPLETE calls with arguments decoded to a dict when valid JSON
  — the same shape Ollama native produces — so main.py's tool loop is
  unchanged. Invalid JSON stays a string and rides the existing healing path.
- stats: tokens come from `usage` when the server sends it (None = unknown —
  shown as n/a, never fake 0); ttft/tps/total time are measured client-side;
  num_ctx is unknown (0) — the header gauge already renders that honestly.
- busy servers: 429/503 are retried with backoff, then surfaced as
  "engine busy" instead of a raw failure.
- errors name the engine and URL; API keys are sent as Bearer, never logged.
"""

import asyncio
import json
import time

import httpx

import launch_profiles
import ollama
import store

from .base import Engine, HealthResult, ModelInfo

_THINK_OPEN = "<think>"
_THINK_CLOSE = "</think>"
_DATA_URI_PREFIX = {  # b64 magic -> mime for data-URI image parts
    "iVBORw0KGgo": "image/png",
    "/9j/": "image/jpeg",
    "UklGR": "image/webp",
    "R0lGOD": "image/gif",
}


def normalize_base_url(url):
    url = (url or "").strip()
    if not url:
        return url
    if "://" not in url:
        url = f"http://{url}"
    url = url.rstrip("/")
    if not url.endswith("/v1"):
        url = f"{url}/v1"
    return url


def _image_mime(b64):
    for magic, mime in _DATA_URI_PREFIX.items():
        if b64.startswith(magic):
            return mime
    return "image/png"


def _to_openai_messages(messages):
    """Translate harness messages: images -> OpenAI content parts."""
    out = []
    pending_ids = []
    for msg in messages:
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            calls = []
            pending_ids = []
            for i, tc in enumerate(msg["tool_calls"]):
                fn = tc.get("function") or {}
                args = fn.get("arguments")
                if not isinstance(args, str):
                    args = json.dumps(args if args is not None else {})
                cid = tc.get("id") or f"call_{len(out)}_{i}"
                pending_ids.append(cid)
                calls.append({"id": cid, "type": "function",
                              "function": {"name": fn.get("name", ""), "arguments": args}})
            msg = {**msg, "tool_calls": calls}
        elif msg.get("role") == "tool" and pending_ids and not msg.get("tool_call_id"):
            msg = {**msg, "tool_call_id": pending_ids.pop(0)}
        images = msg.get("images")
        if not images:
            out.append(msg)
            continue
        parts = [{"type": "text", "text": msg.get("content") or ""}]
        for b64 in images:
            parts.append({
                "type": "image_url",
                "image_url": {"url": f"data:{_image_mime(b64)};base64,{b64}"},
            })
        out.append({**msg, "content": parts, "images": None})
    return out


class _ThinkSplitter:
    """Route content-channel text into thinking vs answer when the server
    inlines <think> tags (GGUF imports with bare templates)."""

    def __init__(self):
        self.in_think = False
        self.carry = ""

    def feed(self, text):
        """-> list[(channel, text)]; channel is 'thinking' or 'content'."""
        buf = self.carry + text
        self.carry = ""
        out = []
        while buf:
            tag = _THINK_CLOSE if self.in_think else _THINK_OPEN
            idx = buf.find(tag)
            if idx == -1:
                # hold back a partial tag at the tail of the chunk
                keep = 0
                for n in range(min(len(buf), len(tag) - 1), 0, -1):
                    if tag.startswith(buf[-n:]):
                        keep = n
                        break
                body = buf[: len(buf) - keep] if keep else buf
                if body:
                    out.append(("thinking" if self.in_think else "content", body))
                self.carry = buf[len(buf) - keep:] if keep else ""
                break
            if idx > 0:
                out.append(("thinking" if self.in_think else "content", buf[:idx]))
            self.in_think = not self.in_think
            buf = buf[idx + len(tag):]
            if self.in_think:
                out.append(("think_marker", "\n"))  # open — newline after <think>
            else:
                out.append(("think_marker", "\n\n"))  # close — gap before answer
        return out

    def flush(self):
        """Stream ended inside a think block: close it (answer never came)."""
        rest = self.carry
        self.carry = ""
        out = []
        if rest:
            out.append(("thinking" if self.in_think else "content", rest))
        if self.in_think:
            out.append(("think_end", "\n</think>"))
            self.in_think = False
        return out


class OpenAICompat(Engine):
    def __init__(self, base_url, api_key="", extra_headers=None, max_tokens_default=0):
        super().__init__(
            name="openai_compat",
            base_url=normalize_base_url(base_url),
            api_key=api_key,
        )
        self.extra_headers = extra_headers or {}
        self.max_tokens_default = max_tokens_default or 0
        self._cap_cache = {}

    def verb_caps(self):
        # start/stop depend on launch profiles: a detected binary or a saved
        # custom command makes "start" real; stop is real only while su1ra
        # actually has one running (user-started servers are never touched).
        return {
            "pull": False, "remove": False, "library": False, "unload": False,
            "start": bool(launch_profiles.find_llama_server() or launch_profiles.find_lms() or launch_profiles.custom_profiles()),
            "stop": launch_profiles.has_spawned(),
        }

    # ----- streaming -----

    def stream_chat(self, model, messages, system_prompt="", temperature=0.7,
                    num_ctx=0, tools=None, think=None, max_tokens=None):
        return self._stream_chat(
            model, messages, system_prompt, temperature, tools, think, max_tokens
        )

    async def _stream_chat(self, model, messages, system_prompt, temperature,
                           tools, think, max_tokens):
        cap = self.max_tokens_default if max_tokens is None else (max_tokens or 0)
        payload_messages = ([{"role": "system", "content": system_prompt}] if system_prompt.strip() else []) + messages
        body = {
            "model": model,
            "messages": _to_openai_messages(payload_messages),
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": temperature,
        }
        if cap > 0:
            body["max_tokens"] = cap
        effort = str(think).strip().lower() if think is not None else ""
        if effort in ("low", "medium", "high"):
            body["reasoning_effort"] = effort  # honored where the server supports it
        elif think is False or effort in ("off", "false", "0"):
            # /think off: no reasoning_effort equivalent to "off" on the
            # OpenAI wire — the suppression mechanism is the chat-template
            # kwarg (llama.cpp/vLLM honor it for Qwen3-family templates;
            # a server that doesn't know it either ignores the field or
            # 400s, which the retry below strips and retries without)
            body["chat_template_kwargs"] = {"enable_thinking": False}
            body["reasoning_effort"] = "none"  # templates keyed on effort (not enable_thinking) honor this
        if tools:
            body["tools"] = tools

        url = f"{self.base_url}/chat/completions"
        headers = {**self._auth_headers(), **self.extra_headers}
        t0 = time.perf_counter()
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=5.0)) as client:
                    async with client.stream("POST", url, json=body, headers=headers) as resp:
                        if resp.status_code in (429, 503) and attempt < 2:
                            await asyncio.sleep(0.5 * (attempt + 1) * 3)  # 1.5s, 3s backoff
                            continue
                        if resp.status_code == 400:
                            peek = (await resp.aread()).decode(errors="replace")[:300]
                            if "stream_options" in peek and attempt < 2:
                                body.pop("stream_options")  # server rejects include_usage
                                continue
                            if ("chat_template_kwargs" in peek or "enable_thinking" in peek or "reasoning_effort" in peek) and attempt < 2:
                                body.pop("chat_template_kwargs", None)  # server rejects think-off
                                body.pop("reasoning_effort", None)
                                continue
                            yield {"error": self._request_error(400, peek)}
                            return
                        if resp.status_code != 200:
                            peek = (await resp.aread()).decode(errors="replace")[:300]
                            yield {"error": self._request_error(resp.status_code, peek)}
                            return
                        async for chunk in self._consume_sse(resp, model, t0):
                            yield chunk
                        return
            except httpx.HTTPError as exc:
                yield {"error": (
                    f"Cannot reach {self.name} server at {self.base_url} "
                    f"({exc.__class__.__name__})"
                )}
                return
        yield {"error": f"engine busy at {self.base_url} — the server kept returning 429/503 (its slots are full; try again shortly)"}

    def _request_error(self, status, body):
        if status in (401, 403):
            return f"{self.base_url} rejected the request (HTTP {status}) — set the API key in /settings"
        if status == 404:
            return f"no such model or route at {self.base_url} (HTTP 404) — check the model id and server path"
        friendly = ollama.friendly_load_error(body)
        if friendly:
            return friendly
        return f"{self.base_url} returned HTTP {status}: {body}"

    async def _consume_sse(self, resp, model, t0):
        ttft = None
        t_first_content = None
        think_start = None
        think_end = None
        think_tokens = 0
        output_tokens = 0
        saw_thinking = False
        splitter = _ThinkSplitter()
        tool_acc = {}
        tool_order = []
        usage = None

        async for line in resp.aiter_lines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
            except json.JSONDecodeError:
                continue
            if obj.get("error"):
                friendly = ollama.friendly_load_error(str(obj["error"]))
                yield {"error": friendly or str(obj["error"])}
                return
            choices = obj.get("choices") or []
            delta = (choices[0].get("delta") or {}) if choices else {}
            finish = choices[0].get("finish_reason") if choices else None
            if obj.get("usage"):
                usage = obj["usage"]

            reasoning = delta.get("reasoning_content") or delta.get("reasoning") or ""
            content = delta.get("content") or ""
            now = time.perf_counter()
            if ttft is None and (reasoning or content):
                ttft = now - t0

            if reasoning:
                if not saw_thinking:
                    saw_thinking = True
                    yield {"delta": f"{_THINK_OPEN}\n"}
                think_tokens += 1
                if think_start is None:
                    think_start = now
                yield {"delta": reasoning}

            if content:
                for channel, text in splitter.feed(content):
                    now = time.perf_counter()
                    if channel == "think_marker":
                        continue
                    if channel == "think_end":
                        yield {"delta": text}
                        continue
                    if channel == "thinking":
                        if not saw_thinking:
                            saw_thinking = True
                            yield {"delta": f"{_THINK_OPEN}\n"}
                        think_tokens += 1
                        if think_start is None:
                            think_start = now
                        yield {"delta": text}
                    else:
                        if saw_thinking:
                            saw_thinking = False
                            if think_end is None:
                                think_end = now
                            yield {"delta": f"\n{_THINK_CLOSE}\n\n"}
                        output_tokens += 1
                        if t_first_content is None:
                            t_first_content = now
                        yield {"delta": text}

            for tc in delta.get("tool_calls") or []:
                idx = tc.get("index") or 0
                if idx not in tool_acc:
                    tool_acc[idx] = {"id": tc.get("id") or "", "name": "", "args": ""}
                    tool_order.append(idx)
                fn = tc.get("function") or {}
                if tc.get("id"):
                    tool_acc[idx]["id"] = tc["id"]
                if fn.get("name"):
                    tool_acc[idx]["name"] = fn["name"]
                if fn.get("arguments"):
                    tool_acc[idx]["args"] += fn["arguments"]

            # tool-call fragments are flushed after the stream ends —
            # finish_reason may still be followed by more fragment chunks

        for channel, text in splitter.flush():
            if channel == "think_end":
                yield {"delta": text}

        now = time.perf_counter()
        if saw_thinking:
            yield {"delta": f"\n{_THINK_CLOSE}"}
        if tool_acc:
            calls = []
            for idx in sorted(tool_order):
                entry = tool_acc[idx]
                try:
                    args = json.loads(entry["args"]) if entry["args"].strip() else {}
                    if not isinstance(args, dict):
                        args = {"code": entry["args"]}
                except json.JSONDecodeError:
                    args = entry["args"]  # healing path in main.py handles strings
                calls.append({
                    "id": entry["id"],
                    "type": "function",
                    "function": {"name": entry["name"], "arguments": args},
                })
            yield {"tool_calls": calls}

        prompt_count = usage.get("prompt_tokens") if usage else None
        eval_count = usage.get("completion_tokens") if usage else None
        output_span = now - t_first_content if t_first_content else 0
        stats = {
            "model": model,
            "prompt_tokens": prompt_count,
            "num_ctx": 0,  # unknown over the OpenAI wire — UI shows n/a
            "prompt_tps": None,  # prefill speed is server-side; no standard field
            "ttft": round(ttft, 2) if ttft is not None else None,
            "think_tokens": think_tokens,
            "think_tps": round(think_tokens / (think_end - think_start), 1) if think_tokens and think_start and think_end else None,
            "think_time": round(think_end - think_start, 2) if think_start and think_end else None,
            "output_tokens": output_tokens or eval_count,
            "output_tps": round((eval_count or output_tokens) / output_span, 1) if (eval_count or output_tokens) and output_span > 0 else None,
            "total_time": round(now - t0, 2),
            "eval_count": eval_count,
            "eval_tps": None,
        }
        yield {"stats": stats}
        yield {"done": True, "eval_count": eval_count or 0}

    # ----- discovery -----

    async def list_models(self):
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(f"{self.base_url}/models", headers=self._auth_headers())
                resp.raise_for_status()
                return [
                    ModelInfo(id=m.get("id") or "", display_name=m.get("id") or "", size=None, details={})
                    for m in (resp.json().get("data") or [])
                    if m.get("id")
                ]
        except Exception:
            return []

    async def capabilities(self, model_id: str, refresh: bool = False):
                # user overrides win over the probe (the probe can false-negative on
        # chatty models that answer the test in text instead of calling the
        # tool — /caps tools on|off writes this from the console). Read
        # BEFORE the cache check: an override set after a cached probe must
        # still take effect on the next call.
        try:
            overrides = (json.loads(store.get_setting("cap_overrides") or "{}") or {}).get(model_id) or {}
        except Exception:
            overrides = {}
        if refresh:
            self._cap_cache.pop(model_id, None)
        if model_id in self._cap_cache:
            caps = dict(self._cap_cache[model_id])
            for k, v in overrides.items():
                if k in caps and v is not None:
                    caps[k] = v
            return caps
        caps = {"tools": False, "thinking": False, "vision": False, "max_context": 0, "server_context": 0}
        dummy_tool = [{
            "type": "function",
            "function": {
                "name": "su1ra_probe",
                "description": "returns the current time",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        }]
        for offer_tools in (True, False):
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0)) as client:
                    resp = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers={**self._auth_headers(), **self.extra_headers},
                        json={
                            "model": model_id,
                            # explicit instruction + real budget: a chatty
                            # model answering "hi" in text (or a thinker
                            # burning 16 tokens on reasoning first) used to
                            # score as toolless and stayed cached that way
                            "messages": [
                                {"role": "system", "content": "You are being tested for tool support. Call the su1ra_probe tool now — do not reply in words."},
                                {"role": "user", "content": "hi"},
                            ],
                            "stream": True,
                            "max_tokens": 1024,
                            **({"tools": dummy_tool} if offer_tools else {}),
                        },
                    )
                    if resp.status_code in (400, 404, 422) and offer_tools:
                        continue  # server rejects tool schema — probe without
                    resp.raise_for_status()
                    saw_think_field = False
                    saw_tool_calls = False
                    inconclusive = False
                    async for line in resp.aiter_lines():
                        line = line.strip()
                        if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                            continue
                        try:
                            obj = json.loads(line[5:])
                        except json.JSONDecodeError:
                            continue
                        delta = ((obj.get("choices") or [{}])[0].get("delta") or {})
                        if delta.get("reasoning_content") or delta.get("reasoning"):
                            saw_think_field = True
                        if delta.get("tool_calls"):
                            saw_tool_calls = True
                            break
                        if (obj.get("choices") or [{}])[0].get("finish_reason") == "length":
                            inconclusive = True
                    caps["thinking"] = saw_think_field
                    caps["tools"] = offer_tools and saw_tool_calls
                    if offer_tools and inconclusive and not saw_tool_calls:
                        return caps
                    break
            except Exception:
                return caps
        # Context: two different numbers. `server_context` = the launch-time
        # working window (llama.cpp /props default_generation_settings.n_ctx,
        # i.e. the -c flag). `max_context` = the model's TRAINED window from
        # the GGUF header (<arch>.context_length) — /props does NOT carry it.
        # The UI labels them separately; "model max" must be the trained one.
        try:  # llama.cpp-only: /props exposes the launch-time context size
            async with httpx.AsyncClient(timeout=4.0) as client:
                resp = await client.get(f"{self.base_url.rsplit('/v1', 1)[0]}/props")
                if resp.status_code == 200:
                    props = resp.json()
                    ctx = (
                        props.get("default_generation_settings", {})
                        .get("n_ctx")
                        or props.get("model", {}).get("n_ctx_train")
                    )
                    if isinstance(ctx, int) and ctx > 0:
                        caps["server_context"] = ctx
                    model_path = props.get("model_path") or ""
                    if model_path:
                        trained = launch_profiles.gguf_context_length(model_path)
                        if trained > 0:
                            caps["max_context"] = trained
                    if not caps.get("max_context"):
                        # non-llama.cpp servers: some expose the trained window
                        # on the model object itself
                        try:
                            mresp = await client.get(f"{self.base_url}/models", headers=self._auth_headers())
                            if mresp.status_code == 200:
                                for m in (mresp.json().get("data") or []):
                                    if m.get("id") == model_id:
                                        trained = m.get("context_length") or (m.get("meta") or {}).get("n_ctx_train") or 0
                                        if isinstance(trained, int) and trained > 0:
                                            caps["max_context"] = trained
                                        break
                        except Exception:
                            pass
        except Exception:
            pass
        for k, v in overrides.items():  # user override > probe (None = probe wins)
            if k in caps and v is not None:
                caps[k] = v
        self._cap_cache[model_id] = caps
        return caps

    async def health(self):
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(f"{self.base_url}/models", headers=self._auth_headers())
                latency = round((time.perf_counter() - t0) * 1000)
                if resp.status_code in (401, 403):
                    return HealthResult(ok=False, reachable=True, auth_ok=False, models=[], latency_ms=latency, error=f"HTTP {resp.status_code} — API key rejected")
                if resp.status_code in (503, 502):
                    # llama.cpp answers 503 while the model loads — reachable, not ready
                    return HealthResult(ok=False, reachable=True, auth_ok=True, models=[], latency_ms=latency, error=f"HTTP {resp.status_code} — model loading (or server busy)")
                resp.raise_for_status()
                models = [m.get("id") for m in (resp.json().get("data") or []) if m.get("id")]
                return HealthResult(ok=True, reachable=True, auth_ok=True, models=models, latency_ms=latency, error=None)
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            return HealthResult(ok=False, reachable=True, auth_ok=True, models=[], latency_ms=None, error=f"HTTP {code} from {self.base_url}")
        except httpx.HTTPError as exc:
            return HealthResult(ok=False, reachable=False, auth_ok=True, models=[], latency_ms=None, error=f"cannot reach {self.base_url} ({exc.__class__.__name__})")
