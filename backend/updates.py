"""In-app update check against GitHub Releases.

The app is local-first: no server, no accounts. The only network call here is
a read of the public releases API for github.com/pranesharp/su1ra — the same
place the installer is downloaded from. Failure is always silent (offline,
rate-limited, repo private): the check returns {ok: False} and the UI simply
shows nothing.

Version source of truth: APP_VERSION below. It is stamped into the frontend
(brand-ver) and packaging/su1ra.iss by hand at release time — keep all three
in sync (the installer went stale at 0.3.2 once because they drifted).
"""
import re
import time

import httpx

APP_VERSION = "0.3.3"
RELEASES_URL = "https://api.github.com/repos/pranesharp/su1ra/releases/latest"
_CACHE_TTL = 3600.0  # one hour: the banner does not need to be fresher
_cache = {"at": 0.0, "data": None}


def _parse_version(tag):
    """'v0.3.3' -> (0, 3, 3). Non-numeric suffixes are ignored; unparseable
    tags return None so the caller can fall back to a plain string compare."""
    if not tag:
        return None
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", str(tag))
    if not m:
        return None
    return tuple(int(x or 0) for x in m.groups())


def is_newer(latest, current=APP_VERSION):
    """True when `latest` (a release tag) is a strictly newer version than
    `current`. Falls back to inequality when either tag is unparseable."""
    a, b = _parse_version(latest), _parse_version(current)
    if a is None or b is None:
        return bool(latest) and str(latest).lstrip("v") != str(current).lstrip("v")
    return a > b


async def check(force=False):
    """Return {ok, current, latest, url, notes, checked_at}.

    ok=False means the check could not run (offline / API error) — the UI
    treats that as "no banner", never as an error.
    """
    now = time.time()
    if not force and _cache["data"] is not None and now - _cache["at"] < _CACHE_TTL:
        return _cache["data"]
    result = {"ok": False, "current": APP_VERSION, "latest": None, "url": None,
              "notes": "", "checked_at": int(now)}
    try:
        async with httpx.AsyncClient(timeout=5.0, headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"su1ra/{APP_VERSION}",
        }) as client:
            resp = await client.get(RELEASES_URL)
            if resp.status_code == 200:
                data = resp.json()
                tag = data.get("tag_name") or ""
                assets = data.get("assets") or []
                exe = next((a for a in assets if str(a.get("name", "")).lower().endswith(".exe")), None)
                result.update({
                    "ok": True,
                    "latest": tag,
                    "url": (exe or {}).get("browser_download_url") or data.get("html_url"),
                    "notes": (data.get("body") or "")[:2000],
                })
    except Exception:
        pass
    _cache["at"] = now
    _cache["data"] = result
    return result
