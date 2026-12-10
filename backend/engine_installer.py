"""One-click llama.cpp installer — the openai_compat engine's setup path.

Mirrors ollama_setup.py's contract: async install(send) reporting
{pct, got, total} / {status} / {ok} / {error} events, so the frontend's
existing OllamaSetup install-progress UI consumes it unchanged.

Build selection (user's decision of record, 2026-12-10):
  NVIDIA dGPU  -> CUDA build on Windows; Vulkan on Linux (llama.cpp ships
                  CUDA release assets for Windows only; Vulkan prebuilt runs
                  well on NVIDIA and needs no CUDA runtime hunt).
  Intel Arc    -> Vulkan (dGPU).
  AMD Radeon   -> Vulkan when it reads as discrete; same fallback as iGPU
                  when it might be an APU (mislabel is harmless: either way
                  the outcome is Vulkan unless RAM is tiny).
  No dGPU      -> iGPU shares RAM dynamically (UMA ~= half of total, so
                  total >= 8 GB means ~4 GB+ available — the user's
                  "at least 4 GB allocated" threshold) -> Vulkan.
                  Otherwise CPU: the simple, always-works choice.
Everything downloads from llama.cpp's GitHub releases into
DATA_DIR/bin/ (find_llama_server() includes it), never system-wide.
"""
import asyncio
import io
import json
import os
import platform
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path

import httpx

import store

DATA_DIR = store.DATA_DIR
BIN_DIR = DATA_DIR / "bin"
_RELEASES_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"
_LOCK = asyncio.Lock()
_RAM_IGPU_VULKAN_GB = 8.0  # UMA ~= half of total: 8 GB total ~= 4 GB shareable


def ram_gb():
    try:
        if os.name == "nt":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return st.ullTotalPhys / 2**30
            return 0.0
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) / 2**20
    except Exception:
        pass
    return 0.0


def _adapters():
    """gpus via gpumon (the same source /api/gpu shows the user):
    [{name, integrated (bool|None), util, mem_gb}] — iGPU first, never raises."""
    try:
        import gpumon
        return gpumon.sample()
    except Exception:
        return []


def _pci_gpus():
    """Fallback adapter scan when gpumon finds nothing (the Intel xe driver
    exposes no gpu_busy_percent/mem_info nodes — Arrow Lake-P). Reads PCI
    vendor ids straight from sysfs; names via lspci when available.
    Returns [{name, integrated}] with the same semantics as gpumon rows."""
    out = []
    VENDOR = {"0x8086": "Intel", "0x10de": "NVIDIA", "0x1002": "AMD", "0x1022": "AMD"}
    for dev in sorted(__import__("glob").glob("/sys/class/drm/card[0-9]*/device")):
        try:
            vid = (Path(dev) / "vendor").read_text().strip().lower()
            cls = (Path(dev) / "class").read_text().strip()  # 0x030000 VGA, 0x030200 3D
        except Exception:
            continue
        if not cls.startswith("0x03"):
            continue
        vendor = VENDOR.get(vid, vid)
        cls_int = int(cls, 16) >> 16
        # 3D controller class = discrete (Intel Arc / NVIDIA attach this way too)
        discrete = cls_int == 0x0302
        name = vendor + (" GPU" if vendor != "Intel" else " Graphics")
        try:
            pcap = __import__("subprocess").run(["lspci", "-s", dev.split("/")[-3].split("card")[1].split(":")[0]], capture_output=True, text=True, timeout=2)
            if pcap.stdout.strip():
                name = pcap.stdout.split(":", 2)[-1].strip() or name
        except Exception:
            pass
        if vendor == "Intel" and "arc" not in name.lower():
            discrete = False  # Intel non-Arc on a VGA slot = iGPU
        out.append({"name": name, "integrated": not discrete})
    return out


def detect_gpu():
    """Decision input for pick_build: the first DISCRETE adapter if any,
    else the first integrated one, plus RAM. Returns
    {kind: nvidia|arc|radeon|igpu|none, name, ram_gb, vulkan_note}."""
    gpus = _adapters()
    if not gpus:
        gpus = _pci_gpus()
    ram = ram_gb()
    discrete = [g for g in gpus if g.get("integrated") is False]
    integrated = [g for g in gpus if g.get("integrated") is True]

    def kind_of(name):
        n = (name or "").lower()
        if "nvidia" in n or "geforce" in n or "rtx" in n or "gtx" in n:
            return "nvidia"
        if "arc" in n:
            return "arc"
        if "radeon" in n or "amd" in n:
            return "radeon"
        if "intel" in n:
            return "igpu"
        return "igpu"

    if discrete:
        g = discrete[0]
        return {"kind": kind_of(g.get("name")), "name": g.get("name") or "discrete GPU",
                "ram_gb": round(ram, 1), "discrete": True}
    if integrated:
        g = integrated[0]
        return {"kind": kind_of(g.get("name")), "name": g.get("name") or "integrated GPU",
                "ram_gb": round(ram, 1), "discrete": False}
    return {"kind": "none", "name": "", "ram_gb": round(ram, 1), "discrete": False}


def pick_build(detect=None):
    """The user's decision table -> {"build": cuda|vulkan|cpu, "reason": str}.
    Pure function — the harness drives it with synthetic detections."""
    d = detect or detect_gpu()
    kind, ram = d.get("kind"), d.get("ram_gb") or 0.0
    if kind == "nvidia":
        if os.name == "nt":
            return {"build": "cuda", "reason": f"{d.get('name') or 'NVIDIA GPU'} — CUDA build (Windows release asset)"}
        return {"build": "vulkan", "reason": f"{d.get('name') or 'NVIDIA GPU'} — Vulkan build (llama.cpp ships no CUDA prebuilt for Linux; Vulkan runs it well)"}
    if kind in ("arc", "radeon"):
        return {"build": "vulkan", "reason": f"{d.get('name')} — Vulkan build"}
    if kind == "igpu" or kind == "none":
        if kind == "igpu" and ram >= _RAM_IGPU_VULKAN_GB:
            return {"build": "vulkan", "reason": f"integrated GPU · {ram:.0f} GB RAM (~{ram / 2:.0f} GB shareable) — Vulkan build"}
        return {"build": "cpu", "reason": f"no discrete GPU{' · ' + format(ram, '.0f') + ' GB RAM' if kind == 'igpu' else ''} — CPU build (simplest, always works)"}
    return {"build": "cpu", "reason": "GPU detection unclear — CPU build (simplest, always works)"}


def _asset_name(build):
    """Release-asset filename for this platform + build. llama.cpp release
    assets (ggml-org/llama.cpp): llama-b<build>-bin-{ubuntu,win}-{cpu|vulkan|
    cuda}-x64.zip (+ cudart zip for win cuda)."""
    system = platform.system()
    if system == "Linux":
        return {"cuda": None,  # no CUDA prebuilt on Linux -> vulkan (handled upstream)
                "vulkan": "llama-{v}-bin-ubuntu-vulkan-x64.zip",
                "cpu": "llama-{v}-bin-ubuntu-x64.zip"}.get(build)
    if system == "Windows":
        return {"cuda": "llama-{v}-bin-win-cuda-12.4-x64.zip",
                "vulkan": "llama-{v}-bin-win-vulkan-x64.zip",
                "cpu": "llama-{v}-bin-win-cpu-x64.zip"}.get(build)
    return None


def match_asset(assets, build):
    """Pick the release asset for `build` from a list of asset dicts
    [{name, ...}] (or bare names). Pure — the harness feeds it real-shaped
    asset lists. Returns (name, url) or (None, reason)."""
    names = [a if isinstance(a, str) else (a.get("name") or "") for a in assets]
    pat = _asset_name(build)
    if pat is None:
        return None, f"no prebuilt llama.cpp asset for this platform ({platform.system()}) — brew install llama.cpp, or build from source"
    # newest version tag wins: llama.cpp asset names embed b<build> numbers;
    # pick the highest build number among matches
    import re
    best = None
    best_n = -1
    for n in names:
        pat_rx = re.escape(pat.replace("{v}", "\x00")).replace("\x00", r"(b\d+)")
        m = re.fullmatch(pat_rx, n)
        if m and int(m.group(1)[1:]) > best_n:
            best_n = int(m.group(1)[1:])
            best = n
    if not best:
        return None, f"no {build} asset found in the release (looked for {pat.replace('{v}', 'b<build>')})"
    url = next((a.get("browser_download_url") for a in assets
                if isinstance(a, dict) and a.get("name") == best), "")
    return best, url or f"https://github.com/ggml-org/llama.cpp/releases/latest/download/{best}"


def install_dir():
    return BIN_DIR


def installed_server_path():
    p = BIN_DIR / ("llama-server.exe" if os.name == "nt" else "llama-server")
    return str(p) if p.is_file() else None


async def install(send):
    """Download + unpack the pick_build() llama.cpp release into DATA_DIR/bin.
    Event contract identical to ollama_setup.install."""
    if _LOCK.locked():
        await send({"error": "an install is already running"})
        return
    async with _LOCK:
        choice = pick_build()
        build = choice["build"]
        await send({"status": f"detecting hardware: {choice['reason']}"})
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(20.0), follow_redirects=True) as client:
                r = await client.get(_RELEASES_API, headers={"Accept": "application/vnd.github+json"})
                r.raise_for_status()
                rel = r.json()
        except Exception as exc:
            await send({"error": f"cannot reach github releases ({exc.__class__.__name__}) — check the connection"})
            return
        assets = rel.get("assets") or []
        tag = rel.get("tag_name") or "latest"
        name, url = match_asset(assets, build)
        if not name:
            # cuda-on-linux and other gaps fall back cleanly
            fallback = "vulkan" if build == "cuda" else None
            if fallback:
                await send({"status": f"no {build} asset in {tag} — falling back to {fallback}"})
                name, url = match_asset(assets, fallback)
            if not name:
                await send({"error": url or f"no usable release asset in {tag}"})
                return
        total = next((a.get("size") for a in assets if a.get("name") == name), 0) or 0
        BIN_DIR.mkdir(parents=True, exist_ok=True)
        fd, tmppath = tempfile.mkstemp(suffix=".zip.download", dir=str(BIN_DIR))
        os.close(fd)
        tmp = Path(tmppath)
        try:
            await send({"status": f"downloading {name} ({tag})"})
            got = 0
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(None, connect=15.0), follow_redirects=True
            ) as client:
                async with client.stream("GET", url) as resp:
                    if resp.status_code != 200:
                        await send({"error": f"download failed: HTTP {resp.status_code}"})
                        return
                    with open(tmp, "wb") as f:
                        async for chunk in resp.aiter_bytes(1 << 16):
                            f.write(chunk)
                            got += len(chunk)
                            if total:
                                await send({"pct": round(got * 100 / total), "got": got, "total": total})
            await send({"status": "extracting"})
            server_member = "llama-server.exe" if os.name == "nt" else "llama-server"
            with zipfile.ZipFile(io.BytesIO(tmp.read_bytes())) as zf:
                hit = [n for n in zf.namelist() if os.path.basename(n) == server_member]
                if not hit:
                    await send({"error": f"asset {name} has no {server_member} inside — release layout changed?"})
                    return
                zf.extractall(BIN_DIR)
            binp = BIN_DIR / server_member
            if not binp.is_file():
                # some assets nest one dir deep — lift it
                for n in hit:
                    cand = BIN_DIR / n
                    if cand.is_file():
                        shutil.move(str(cand), str(binp))
                        break
            if os.name != "nt":
                binp.chmod(binp.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            await send({"status": "checking the binary runs"})
            proc = await asyncio.create_subprocess_exec(
                str(binp), "--version",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            )
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=20)
            if proc.returncode != 0:
                await send({"error": f"installed binary failed to run (exit {proc.returncode}): {out[:200].decode(errors='replace')}"})
                return
            await send({"ok": True, "build": build, "reason": choice["reason"],
                        "path": str(binp), "version": out.decode(errors="replace").strip()[:120] or tag})
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass
