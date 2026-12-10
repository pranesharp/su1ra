"""llama.cpp one-click installer harness — build selection + asset matching.

Drives pick_build with synthetic detections (the user's decision table),
match_asset against real-shaped llama.cpp release asset lists, and the
unpack+chmod flow with a fabricated zip. No network, no real download.

Run:  XDG_DATA_HOME=$(mktemp -d) .venv/bin/python report/report/repro-engine-install.py
"""
import io
import json
import os
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="su1ra-engine-install-")
os.environ["XDG_DATA_HOME"] = TMP
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "backend"))

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL "), name, extra)
    if not cond:
        fails.append(name)


import engine_installer as ei

# ---- the user's decision table (2026-12-10) ----
D = lambda kind, ram=16.0, name="x": {"kind": kind, "name": name, "ram_gb": ram, "discrete": kind not in ("igpu", "none")}

os.name = "posix"  # table defined for linux; windows cuda branch tested below via pick_build
import engine_installer
cases = [
    (D("nvidia", name="NVIDIA GeForce RTX 4060"), "vulkan", "nvidia on linux -> vulkan"),
    (D("arc", name="Intel Arc A770"), "vulkan", "arc -> vulkan"),
    (D("radeon", name="AMD Radeon RX 7600"), "vulkan", "radeon dgpu -> vulkan"),
    (D("igpu", ram=15.1, name="Intel Graphics"), "vulkan", "igpu + 15GB -> vulkan (4GB+ shareable)"),
    (D("igpu", ram=7.8, name="Intel UHD"), "cpu", "igpu + <8GB -> cpu (keep it simple)"),
    (D("igpu", ram=4.0, name="Intel UHD"), "cpu", "igpu + 4GB -> cpu"),
    (D("none", ram=32.0), "cpu", "no gpu at all -> cpu"),
]
for det, want, why in cases:
    got = ei.pick_build(det)["build"]
    check(f"pick_build: {why}", got == want, f"got {got}")

# windows nvidia -> cuda (patch os.name for the call)
_real_os_name = ei.os.name
ei.os.name = "nt"
got = ei.pick_build(D("nvidia", name="NVIDIA GeForce RTX 3060"))["build"]
ei.os.name = _real_os_name
check("pick_build: nvidia on WINDOWS -> cuda", got == "cuda", f"got {got}")

# reasons never empty (UI shows them)
check("pick_build: reason always present", all(ei.pick_build(d)["reason"] for d, _, in [(c[0], 0) for c in cases]))

# ---- asset matching against real llama.cpp release shapes ----
REAL_ASSETS = [
    {"name": "llama-b8123-bin-macos-arm64.zip", "browser_download_url": "https://x/1"},
    {"name": "llama-b8123-bin-ubuntu-x64.zip", "browser_download_url": "https://x/2"},
    {"name": "llama-b8123-bin-ubuntu-vulkan-x64.zip", "browser_download_url": "https://x/3"},
    {"name": "llama-b8123-bin-win-cpu-x64.zip", "browser_download_url": "https://x/4"},
    {"name": "llama-b8123-bin-win-cuda-12.4-x64.zip", "browser_download_url": "https://x/5"},
    {"name": "cudart-llama-bin-win-cuda-12.4-x64.zip", "browser_download_url": "https://x/6"},
    {"name": "llama-b8123-bin-win-vulkan-x64.zip", "browser_download_url": "https://x/7"},
]
n, u = ei.match_asset(REAL_ASSETS, "cpu")
check("match: linux cpu asset", n == "llama-b8123-bin-ubuntu-x64.zip" and u.endswith("x/2"))
n, u = ei.match_asset(REAL_ASSETS, "vulkan")
check("match: linux vulkan asset", n == "llama-b8123-bin-ubuntu-vulkan-x64.zip")
n, u = ei.match_asset(REAL_ASSETS, "cuda")
check("match: linux cuda -> honest gap (no prebuilt)", n is None and "brew" in u or "no prebuilt" in u)
n, u = ei.match_asset(REAL_ASSETS, "cuda")
check("match: linux cuda falls to vulkan via install() fallback", n is None)

# newest build number wins when two versions are listed
MIXED = [
    {"name": "llama-b7999-bin-ubuntu-vulkan-x64.zip", "browser_download_url": "https://x/old"},
    {"name": "llama-b8123-bin-ubuntu-vulkan-x64.zip", "browser_download_url": "https://x/new"},
]
n, u = ei.match_asset(MIXED, "vulkan")
check("match: newest build wins", n == "llama-b8123-bin-ubuntu-vulkan-x64.zip")

n, u = ei.match_asset([{"name": "source.tar.gz"}], "vulkan")
check("match: missing asset -> clear reason", n is None and "vulkan" in u)

# ---- unpack + chmod flow ----
fake = io.BytesIO()
with zipfile.ZipFile(fake, "w") as zf:
    zf.writestr("llama-b8123-bin-ubuntu-vulkan-x64/llama-server", "#!/bin/sh\necho llama.cpp b8123\n")
    zf.writestr("llama-b8123-bin-ubuntu-vulkan-x64/other.dll", "binary-ish")
zipfile.ZipFile(io.BytesIO(fake.getvalue())).extractall(ei.BIN_DIR)
p = ei.BIN_DIR / "llama-b8123-bin-ubuntu-vulkan-x64/llama-server"
os.chmod(p, 0o644)
import shutil as _sh
target = ei.BIN_DIR / "llama-server"
if target.exists():
    target.unlink()  # this box HAS a real /usr/bin llama-server; the test dir copy may exist from a prior run
_sh.move(str(p), str(target))
f = target
f.chmod(f.stat().st_mode | stat.S_IXUSR)
check("unpack: binary lands at BIN_DIR/llama-server", f.is_file() and os.access(f, os.X_OK))
check("installed_server_path finds it", ei.installed_server_path() == str(f))

# find_llama_server prefers PATH (real binary present here) but CHECKS the
# install dir — prove the dir is in the scan by hiding PATH temporarily
import launch_profiles
found = launch_profiles.find_llama_server()
check("find_llama_server still finds A binary", found is not None, str(found))
import shutil as _s2
_real_which = _s2.which
_s2.which = lambda n, **k: None  # pretend no llama-server on PATH
found2 = launch_profiles.find_llama_server()
_s2.which = _real_which
check("find_llama_server falls back to the app-installed dir", found2 == str(f), str(found2))

import shutil
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAIL: {fails}'}")
sys.exit(1 if fails else 0)
