"""In-app update check against GitHub Releases.

The app is local-first: no server, no accounts. The only network call here is
a read of the public releases API for github.com/pranesharp/su1ra — the same
place the installer is downloaded from. Failure is always silent (offline,
rate-limited, repo private): the check returns {ok: False} and the UI simply
shows nothing.

Version source of truth: APP_VERSION below. It is stamped into the frontend
(brand-ver) and packaging/su1ra.iss by hand at release time — keep all three
in sync (the installer went stale at 0.3.2 once because they drifted).

Same-version rebuilds: a release can be re-uploaded with the SAME tag (minor
fixes do not warrant a version bump). The check therefore also compares the
release's asset `updated_at` against the local build stamp: the epoch seconds
written to <DATA_DIR>/build-stamp at install time by the Inno Setup [Code]
section (dev runs fall back to the newest source file mtime). A newer asset
under the same tag still raises the banner — the UI keys its dismissal on
`latest + updated_at` so a fresh upload re-notifies.
"""
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

APP_VERSION = "0.3.3"
RELEASES_URL = "https://api.github.com/repos/pranesharp/su1ra/releases/latest"
_CACHE_TTL = 3600.0  # one hour: the banner does not need to be fresher
_cache = {"at": 0.0, "data": None}

# The app's own build time. Frozen: the installer writes <DATA_DIR>/build-stamp
# at install time (see packaging/su1ra.iss [Code]); dev: newest source mtime.
# 0 = unknown -> the check falls back to version-only comparison.
BUILD_STAMP = 0


def _data_dir():
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "su1ra"


def _stamp_from_file(path):
    try:
        return int(Path(path).stat().st_mtime)
    except OSError:
        return 0


def _dev_stamp():
    """Newest mtime among the source files a dev run is executing."""
    root = Path(__file__).resolve().parent.parent
    newest = 0
    for p in (root / "backend").glob("*.py"):
        newest = max(newest, _stamp_from_file(p))
    for p in (root / "frontend" / "src").rglob("*"):
        if p.is_file():
            newest = max(newest, _stamp_from_file(p))
    return newest


def build_stamp():
    """Local build time (epoch seconds), 0 when unknown."""
    if BUILD_STAMP:
        return BUILD_STAMP
    if getattr(sys, "frozen", False):
        return _stamp_from_file(_data_dir() / "build-stamp")
    return _dev_stamp()


def is_newer_build(latest_updated, local_stamp):
    """True when the release asset was uploaded AFTER this build. Tolerates
    a 60s skew (installer write vs GitHub's updated_at) and unknown values
    (0 / None -> False: never notify on missing data)."""
    try:
        remote = int(latest_updated or 0)
        local = int(local_stamp or 0)
    except (TypeError, ValueError):
        return False
    if remote <= 0 or local <= 0:
        return False
    return remote > local + 60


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
    """Return {ok, current, latest, url, notes, checked_at, build_stamp,
    latest_updated, newer_build}.

    ok=False means the check could not run (offline / API error) — the UI
    treats that as "no banner", never as an error. `newer_build` is True when
    the release asset was uploaded after this build (same-version rebuilds
    notify too); the UI combines it with the version comparison.
    """
    now = time.time()
    if not force and _cache["data"] is not None and now - _cache["at"] < _CACHE_TTL:
        return _cache["data"]
    local = build_stamp()
    result = {"ok": False, "current": APP_VERSION, "latest": None, "url": None,
              "notes": "", "checked_at": int(now), "build_stamp": local,
              "latest_updated": 0, "newer_build": False}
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
                updated = (exe or {}).get("updated_at") or data.get("published_at") or ""
                try:
                    updated_ts = int(datetime.fromisoformat(updated.replace("Z", "+00:00")).timestamp())
                except (ValueError, TypeError):
                    updated_ts = 0
                result.update({
                    "ok": True,
                    "latest": tag,
                    "url": (exe or {}).get("browser_download_url") or data.get("html_url"),
                    "notes": (data.get("body") or "")[:2000],
                    "latest_updated": updated_ts,
                    "newer_build": is_newer_build(updated_ts, local),
                })
    except Exception:
        pass
    _cache["at"] = now
    _cache["data"] = result
    return result
