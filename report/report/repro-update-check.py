"""In-app update check harness.

Covers: version comparison (is_newer), the /api/update/check route with a
mocked GitHub Releases response (newer / same / older / error / cache),
and the no-network failure path (ok=False, never raises). No real network.

Run:  XDG_DATA_HOME=$(mktemp -d) .venv/bin/python report/report/repro-update-check.py
"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TMP = tempfile.mkdtemp(prefix="su1ra-update-")
os.environ["XDG_DATA_HOME"] = TMP
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "backend"))

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL "), name, extra)
    if not cond:
        fails.append(name)


# ---- mock GitHub Releases API ----
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    payload = None
    code = 200

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps(H.payload or {}).encode()
        self.send_response(H.code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = ThreadingHTTPServer(("127.0.0.1", 0), H)
PORT = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()
MOCK = f"http://127.0.0.1:{PORT}/releases/latest"

import updates

updates.RELEASES_URL = MOCK  # pin the module attr — the harness never touches the live web

# ---- pure version comparison ----
check("APP_VERSION is a version string", isinstance(updates.APP_VERSION, str) and updates.APP_VERSION.count(".") >= 1)
check("newer patch -> True", updates.is_newer("v0.3.4", "0.3.3") is True)
check("same -> False", updates.is_newer("v0.3.3", "0.3.3") is False)
check("older -> False", updates.is_newer("v0.3.2", "0.3.3") is False)
check("minor bump -> True", updates.is_newer("v0.4.0", "0.3.3") is True)
check("major bump -> True", updates.is_newer("v1.0.0", "0.3.3") is True)
check("unparseable tag falls back to inequality", updates.is_newer("nightly", "0.3.3") is True)
check("empty tag -> False", updates.is_newer("", "0.3.3") is False)

# ---- same-version rebuild detection (build stamp vs asset updated_at) ----
check("newer build -> True", updates.is_newer_build(2000, 1000) is True)
check("older build -> False", updates.is_newer_build(1000, 2000) is False)
check("same build -> False", updates.is_newer_build(1000, 1000) is False)
check("within 60s skew -> False", updates.is_newer_build(1030, 1000) is False)
check("just past skew -> True", updates.is_newer_build(1061, 1000) is True)
check("unknown remote -> False", updates.is_newer_build(0, 1000) is False)
check("unknown local -> False", updates.is_newer_build(2000, 0) is False)
check("None values -> False", updates.is_newer_build(None, None) is False)
check("build_stamp is a positive int", isinstance(updates.build_stamp(), int) and updates.build_stamp() > 0)


def run(coro):
    import asyncio
    return asyncio.run(coro)


# ---- route: newer release ----
H.code, H.payload = 200, {
    "tag_name": "v0.3.4",
    "html_url": "https://github.com/pranesharp/su1ra/releases/tag/v0.3.4",
    "body": "fixes",
    "assets": [{"name": "Su1ra-setup-x64.exe",
                "browser_download_url": "https://github.com/pranesharp/su1ra/releases/download/v0.3.4/Su1ra-setup-x64.exe"}],
}
updates._cache["data"] = None
r = run(updates.check(force=True))
check("newer release: ok", r["ok"] is True)
check("newer release: latest tag", r["latest"] == "v0.3.4")
check("newer release: exe asset url preferred", r["url"].endswith("Su1ra-setup-x64.exe"))
check("newer release: notes carried", r["notes"] == "fixes")
check("newer release: is_newer true", updates.is_newer(r["latest"], r["current"]) is True)

# ---- route: same release -> no banner ----
H.payload = {"tag_name": "v0.3.3", "html_url": "https://x", "body": "", "assets": []}
updates._cache["data"] = None
r = run(updates.check(force=True))
check("same release: ok, not newer", r["ok"] is True and updates.is_newer(r["latest"], r["current"]) is False)

# ---- route: same tag, asset re-uploaded AFTER this build -> newer_build ----
import datetime as _dt
_old = _dt.datetime(2020, 1, 1, tzinfo=_dt.timezone.utc).isoformat().replace("+00:00", "Z")
_new = _dt.datetime(2030, 1, 1, tzinfo=_dt.timezone.utc).isoformat().replace("+00:00", "Z")
H.payload = {"tag_name": "v0.3.3", "html_url": "https://x", "body": "", "assets": [
    {"name": "Su1ra-setup-x64.exe", "browser_download_url": "https://x/Su1ra-setup-x64.exe",
     "updated_at": _new}]}
updates._cache["data"] = None
r = run(updates.check(force=True))
check("same tag + newer asset -> newer_build true", r["newer_build"] is True)
check("same tag + newer asset -> latest_updated parsed", r["latest_updated"] > 0)
check("same tag + newer asset -> version still equal", updates.is_newer(r["latest"], r["current"]) is False)
H.payload = {"tag_name": "v0.3.3", "html_url": "https://x", "body": "", "assets": [
    {"name": "Su1ra-setup-x64.exe", "browser_download_url": "https://x/Su1ra-setup-x64.exe",
     "updated_at": _old}]}
updates._cache["data"] = None
r = run(updates.check(force=True))
check("same tag + older asset -> newer_build false", r["newer_build"] is False)
H.payload = {"tag_name": "v0.3.3", "html_url": "https://x", "body": "", "assets": []}
updates._cache["data"] = None
r = run(updates.check(force=True))
check("same tag + no asset timestamp -> newer_build false", r["newer_build"] is False)

# ---- route: older release -> no banner ----
H.payload = {"tag_name": "v0.3.2", "html_url": "https://x", "body": "", "assets": []}
updates._cache["data"] = None
r = run(updates.check(force=True))
check("older release: not newer", updates.is_newer(r["latest"], r["current"]) is False)

# ---- route: no exe asset -> falls back to html_url ----
H.payload = {"tag_name": "v0.3.4", "html_url": "https://github.com/pranesharp/su1ra/releases/tag/v0.3.4", "body": "", "assets": []}
updates._cache["data"] = None
r = run(updates.check(force=True))
check("no exe asset -> html_url fallback", r["url"] == "https://github.com/pranesharp/su1ra/releases/tag/v0.3.4")

# ---- route: API error -> ok False, never raises ----
H.code, H.payload = 500, {"message": "boom"}
updates._cache["data"] = None
r = run(updates.check(force=True))
check("API 500 -> ok False, no raise", r["ok"] is False and r["latest"] is None)

# ---- route: unreachable host -> ok False ----
updates.RELEASES_URL = "http://127.0.0.1:1/releases/latest"
updates._cache["data"] = None
r = run(updates.check(force=True))
check("unreachable -> ok False, no raise", r["ok"] is False)

# ---- cache: second call within TTL does not refetch ----
updates.RELEASES_URL = MOCK
H.code, H.payload = 200, {"tag_name": "v0.3.4", "html_url": "https://x", "body": "", "assets": []}
updates._cache["data"] = None
first = run(updates.check(force=True))
H.payload = {"tag_name": "v9.9.9", "html_url": "https://x", "body": "", "assets": []}
second = run(updates.check(force=False))
check("cache: second call serves cached result", second["latest"] == first["latest"] == "v0.3.4")
third = run(updates.check(force=True))
check("cache: force=1 refetches", third["latest"] == "v9.9.9")

# ---- route through the app ----
from fastapi.testclient import TestClient
import main
client = TestClient(main.app)
H.payload = {"tag_name": "v0.3.4", "html_url": "https://x", "body": "notes", "assets": []}
updates._cache["data"] = None
resp = client.get("/api/update/check?force=1")
check("GET /api/update/check -> 200", resp.status_code == 200)
j = resp.json()
check("route returns current + latest", j.get("current") == updates.APP_VERSION and j.get("latest") == "v0.3.4")
check("route ok true", j.get("ok") is True)

# ---- installer download: url guard ----
check("download url: https github ok", updates.clean_download_url(
    "https://github.com/pranesharp/su1ra/releases/download/v0.3.4/Su1ra-setup-x64.exe")[1] is None)
check("download url: objects.githubusercontent ok", updates.clean_download_url(
    "https://objects.githubusercontent.com/x/Su1ra-setup-x64.exe")[1] is None)
check("download url: http rejected", updates.clean_download_url("http://github.com/a.exe")[0] is None)
check("download url: foreign host rejected", updates.clean_download_url("https://evil.example/a.exe")[0] is None)
check("download url: lookalike host rejected", updates.clean_download_url("https://github.com.evil.example/a.exe")[0] is None)
check("download url: empty rejected", updates.clean_download_url("")[0] is None)
check("download name from url", updates._download_name(
    "https://github.com/x/y/releases/download/v1/Su1ra-setup-x64.exe") == "Su1ra-setup-x64.exe")
check("download name default when no basename", updates._download_name("https://github.com/") == updates.DEFAULT_DOWNLOAD_NAME)


# ---- installer download: streaming against a fake httpx client ----
import types


class _FakeResp:
    def __init__(self, chunks, status=200, length=None):
        self._chunks = chunks
        self.status_code = status
        self.headers = {"content-length": str(length if length is not None else sum(len(c) for c in chunks))}

    async def aiter_bytes(self, n=65536):
        for c in self._chunks:
            yield c


class _FakeStream:
    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, *a):
        return False


class _FakeClient:
    resp = _FakeResp([b"installer-bytes"])
    seen = []

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def stream(self, method, url):
        _FakeClient.seen.append((method, url))
        return _FakeStream(_FakeClient.resp)


_real_httpx = updates.httpx
updates.httpx = types.SimpleNamespace(AsyncClient=_FakeClient, Timeout=lambda *a, **k: None)

DL_DIR = os.path.join(TMP, "downloads")
EXE = "https://github.com/pranesharp/su1ra/releases/download/v0.3.4/Su1ra-setup-x64.exe"
r = run(updates.download(EXE, dest_dir=DL_DIR))
check("download: ok", r["ok"] is True, str(r))
check("download: path in dest dir", r["ok"] and os.path.dirname(r["path"]) == DL_DIR)
check("download: filename kept", r["ok"] and r["filename"] == "Su1ra-setup-x64.exe")
check("download: bytes counted", r["ok"] and r["bytes"] == len(b"installer-bytes"))
check("download: file written", r["ok"] and open(r["path"], "rb").read() == b"installer-bytes")
check("download: streamed the release url", _FakeClient.seen[-1] == ("GET", EXE))
r2 = run(updates.download(EXE, dest_dir=DL_DIR))
check("download: second copy gets -2 suffix", r2["ok"] and r2["filename"] == "Su1ra-setup-x64-2.exe", str(r2))

_FakeClient.resp = _FakeResp([b"x"], status=500)
r = run(updates.download(EXE, dest_dir=DL_DIR))
check("download: HTTP 500 -> ok False", r["ok"] is False and "500" in r["error"])

_FakeClient.resp = _FakeResp([b"x"], length=updates.DOWNLOAD_MAX_BYTES + 1)
r = run(updates.download(EXE, dest_dir=DL_DIR))
check("download: oversize content-length -> ok False", r["ok"] is False and "large" in r["error"])

_FakeClient.resp = _FakeResp([])
r = run(updates.download(EXE, dest_dir=DL_DIR))
check("download: empty body -> ok False", r["ok"] is False)

_FakeClient.resp = _FakeResp([b"installer-bytes"])
r = run(updates.download("https://github.com/pranesharp/su1ra/releases/tag/v0.3.4", dest_dir=DL_DIR))
check("download: release page (no .exe) -> ok False", r["ok"] is False and "installer asset" in r["error"])

r = run(updates.download("https://evil.example/a.exe", dest_dir=DL_DIR))
check("download: foreign host -> ok False, no fetch", r["ok"] is False and "not allowed" in r["error"])

updates.httpx = _real_httpx

# ---- route: POST /api/update/download wiring ----
_calls = []
_real_download = updates.download


async def _fake_download(url=None, dest_dir=None):
    _calls.append(url)
    return {"ok": True, "path": os.path.join(DL_DIR, "Su1ra-setup-x64.exe"), "bytes": 12,
            "filename": "Su1ra-setup-x64.exe"}


updates.download = _fake_download
resp = client.post("/api/update/download", json={"url": EXE})
check("POST /api/update/download -> 200", resp.status_code == 200)
j = resp.json()
check("route returns ok + path", j.get("ok") is True and j.get("path", "").endswith("Su1ra-setup-x64.exe"))
check("route forwards the url", _calls[-1] == EXE)
resp = client.post("/api/update/download")
check("route without body -> 200", resp.status_code == 200 and _calls[-1] is None)
updates.download = _real_download

# ---- frontend source: button calls the route, no window.open ----
_src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "frontend", "src")
app_jsx = open(os.path.join(_src, "App.jsx"), encoding="utf-8").read()
api_js = open(os.path.join(_src, "api.js"), encoding="utf-8").read()
css = open(os.path.join(_src, "index.css"), encoding="utf-8").read()
check("api.js: downloadUpdate posts the route",
      "export const downloadUpdate" in api_js and "/api/update/download" in api_js)
check("App.jsx: banner calls api.downloadUpdate", "api.downloadUpdate(updateInfo.url" in app_jsx)
check("App.jsx: no window.open for the update url", "window.open(updateInfo.url" not in app_jsx)
check("App.jsx: busy label + disabled button",
      "[ downloading… ]" in app_jsx and "disabled={updateDl.busy}" in app_jsx)
check("App.jsx: saved path shown inline", "// saved to ${res.path}" in app_jsx)
check("css: nudge text flexes, buttons do not",
      ".nudge-row .prompt-note" in css and "flex: 0 0 auto" in css)
check("css: nudge prompt-note margin reset", ".nudge-row .prompt-note" in css and "margin: 0;" in css)

server.shutdown()
import shutil
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAIL: {fails}'}")
sys.exit(1 if fails else 0)
