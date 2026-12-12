"""Web search for the model — backend-agnostic, free-first.

Backends (setting websearch_api):
  searxng  — default. Keyless JSON API. Instance URL from websearch_searxng_url
             (a public one by default; any instance works — self-host for
             unlimited). Aggregates DDG/Brave/Bing under one API: no captcha
             walls, no quota in the user's face.
  brave    — user's free API key (2,000 queries/mo, brave.com/search/api).
             websearch_brave_key. Clean JSON, no scraping.
  duckduckgo — keyless scrape fallback (their "API" is an HTML endpoint).
             Best-effort: their anomaly.js bot-challenge can block datacenter
             IPs; the tool reports that honestly instead of pretending.

Route: POST /api/websearch {query} -> {ok, results: [{title, url, snippet}]}
SSRF-guarded fetcher for reading a result page: blocks loopback/RFC1918/link-
local/metadata IPs, http(s) only, 2 MB cap, 15 s timeout, HTML -> text.
"""
import asyncio
import ipaddress
import json
import re
import socket
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

import store

DEFAULT_SEARXNG = "https://searxng.site/api/search"  # keyless public instance
UA = "Mozilla/5.0 (X11; Linux x86_64) su1ra-local/0.3"
_MAX_RESULTS = 8


def backend():
    api = (store.get_setting("websearch_api") or "searxng").strip().lower()
    return api


def _searxng_url():
    return (store.get_setting("websearch_searxng_url") or "").strip() or DEFAULT_SEARXNG


# ------------------------------------------------------------- backends ----

async def _searxng(query):
    url = _searxng_url()
    async with httpx.AsyncClient(timeout=15.0, headers={"User-Agent": UA}, follow_redirects=True) as c:
        r = await c.get(url, params={"q": query, "format": "json"})
        r.raise_for_status()
        data = r.json()
    out = []
    for item in (data.get("results") or [])[:_MAX_RESULTS]:
        if item.get("url") and item.get("title"):
            out.append({"title": item["title"][:200], "url": item["url"],
                        "snippet": (item.get("content") or "")[:400]})
    return out


BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"  # module attr — tests point it at a mock
DDG_URL = "https://html.duckduckgo.com/html/"  # same


async def _brave(query):
    key = (store.get_setting("websearch_brave_key") or "").strip()
    if not key:
        raise RuntimeError("no Brave API key set — get a free one at brave.com/search/api and paste it in /settings")
    async with httpx.AsyncClient(timeout=15.0, headers={"X-Subscription-Token": key, "User-Agent": UA}) as c:
        r = await c.get(BRAVE_URL, params={"q": query, "count": _MAX_RESULTS})
        r.raise_for_status()
        data = r.json()
    out = []
    for item in ((data.get("web") or {}).get("results") or [])[:_MAX_RESULTS]:
        if item.get("url"):
            out.append({"title": (item.get("title") or "")[:200], "url": item["url"],
                        "snippet": (item.get("description") or "")[:400]})
    return out



async def _duckduckgo(query):
    """HTML endpoint scrape — best-effort. Anomaly/bot walls surface as a
    clear 'blocked' error, never a silent empty result."""
    async with httpx.AsyncClient(timeout=15.0, headers={"User-Agent": UA}, follow_redirects=True) as c:
        r = await c.post(DDG_URL, data={"q": query})
        r.raise_for_status()
        html = r.text
    if "anomaly" in html.lower() or "challenge" in html.lower():
        raise RuntimeError("DuckDuckGo served a bot-challenge (their anti-scrape wall) — switch to the searxng or brave backend in /settings")
    out = []
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.S):
        href, title = m.group(1), __import__("html").unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
        # DDG wraps URLs in /l/?uddg=<urlencoded>
        if "uddg=" in href:
            from urllib.parse import unquote
            href = unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
        if href.startswith("//"):
            href = "https:" + href
        if href and title:
            out.append({"title": title[:200], "url": href, "snippet": ""})
        if len(out) >= _MAX_RESULTS:
            break
    return out


# ----------------------------------------------------------------- API -----

async def search(query):
    """-> {ok, results, backend, error?}. Never raises; quota/blocked/net
    errors come back as {ok: False, error} the tool can read out."""
    q = (query or "").strip()
    if not q:
        return {"ok": False, "error": "empty query", "results": [], "backend": backend()}
    api = backend()
    try:
        if api == "brave":
            results = await _brave(q)
        elif api == "duckduckgo":
            results = await _duckduckgo(q)
        else:
            api = "searxng"
            results = await _searxng(q)
        return {"ok": True, "results": results, "backend": api, "error": None}
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        hint = {429: "quota exhausted (free tier) — wait or switch backend in /settings",
                401: "API key rejected — check it in /settings",
                403: "forbidden — key may lack the plan or the instance is rate-limiting"}.get(code, f"HTTP {code}")
        return {"ok": False, "error": f"search failed: {hint}", "results": [], "backend": api}
    except RuntimeError as exc:
        return {"ok": False, "error": str(exc), "results": [], "backend": api}
    except Exception as exc:
        return {"ok": False, "error": f"search failed ({exc.__class__.__name__}) — is the network up?", "results": [], "backend": api}


# ------------------------------------------------- page fetch (SSRF-safe) --

_BLOCKED_NETS = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
    "172.16.0.0/12", "192.0.0.0/24", "192.168.0.0/16", "198.18.0.0/15",
    "224.0.0.0/3", "::1/128", "fc00::/7", "fe80::/10", "ff00::/8",
)]


def _ssrf_check(ip):
    addr = ipaddress.ip_address(ip)
    return not any(addr in net for net in _BLOCKED_NETS)


_TAGS = re.compile(r"<(script|style|noscript)[^>]*>.*?</\1>", re.S | re.I)
_HTML = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t]{2,}")
_BLANK = re.compile(r"\n{3,}")


def _html_to_text(html):
    html = _TAGS.sub(" ", html)
    text = _HTML.sub("\n", html)
    import html as _h
    text = _h.unescape(text)
    text = _WS.sub(" ", text)
    return _BLANK.sub("\n\n", text).strip()


async def fetch_page(url):
    """Read a result page: SSRF-guarded, text-only, capped. Returns
    {ok, url, title, text} or {ok: False, error}."""
    try:
        u = urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            return {"ok": False, "error": "only http(s) URLs are fetchable"}
        infos = await asyncio.get_event_loop().getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80))
        for info in infos:
            if not _ssrf_check(info[4][0]):
                return {"ok": False, "error": "that URL resolves to an internal address — blocked"}
        async with httpx.AsyncClient(timeout=15.0, headers={"User-Agent": UA}, follow_redirects=True) as c:
            r = await c.get(url)
            r.raise_for_status()
            ctype = r.headers.get("content-type", "")
            if "html" not in ctype and "text" not in ctype and "json" not in ctype:
                return {"ok": False, "error": f"not a text page ({ctype or 'unknown type'})"}
            body = r.text[:2_000_000]
        title = ""
        m = re.search(r"<title[^>]*>(.*?)</title>", body, re.S | re.I)
        if m:
            title = _HTML.sub("", m.group(1)).strip()[:200]
        text = _html_to_text(body)
        return {"ok": True, "url": url, "title": title, "text": text[:20000]}
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"fetch failed ({exc.__class__.__name__})"}
    except socket.gaierror:
        return {"ok": False, "error": "hostname does not resolve"}
