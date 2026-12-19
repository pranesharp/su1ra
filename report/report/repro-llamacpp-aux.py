"""llama.cpp aux-file detection harness (mmproj / mtp).

Covers: _gguf_kind classification, find_ggufs excludes aux files,
detect_aux finds the matching mmproj + mtp for a model, and launch()
builds the right llama-server command (--mmproj / --spec-type draft-mtp
--spec-draft-model) when the toggles are on, and omits them when off.
No real process is spawned — _spawn and _probe are monkeypatched.

Run:  XDG_DATA_HOME=$(mktemp -d) APPDATA=$(mktemp -d) .venv/Scripts/python.exe report/report/repro-llamacpp-aux.py
"""
import os
import sys
import tempfile
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="su1ra-llamacpp-aux-")
os.environ["XDG_DATA_HOME"] = TMP
os.environ["APPDATA"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

import store
store.init_db()

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL "), name, extra)
    if not cond:
        fails.append(name)


import launch_profiles as lp

# ---- _gguf_kind classification ----
check("kind: mmproj", lp._gguf_kind("mmproj-BF16.gguf") == "mmproj")
check("kind: mtp prefix", lp._gguf_kind("mtp-gemma-4-E2B-it.gguf") == "mtp")
check("kind: mtp infix", lp._gguf_kind("gemma-4-E2B-it-mtp.gguf") == "mtp")
check("kind: model", lp._gguf_kind("gemma-4-E2B-it-Q4_K_M.gguf") == "model")

# ---- a temp model dir with a model + its aux files ----
root = Path(TMP) / "models"
root.mkdir(parents=True)
model = root / "gemma-4-E2B-it-Q4_K_M.gguf"
mmproj = root / "mmproj-BF16.gguf"
mtp = root / "mtp-gemma-4-E2B-it.gguf"
for p in (model, mmproj, mtp):
    p.write_bytes(b"x")

lp._GGUF_DIRS = [str(root)]

# find_ggufs excludes aux
models = lp.find_ggufs()
check("find_ggufs: only the model", models == [str(model)], str(models))

# detect_aux finds both
aux = lp.detect_aux(str(model))
check("detect_aux: mmproj found", aux.get("mmproj") == str(mmproj), str(aux.get("mmproj")))
check("detect_aux: mtp found", aux.get("mtp") == str(mtp), str(aux.get("mtp")))

# a model with no aux in its dir -> None
other = Path(TMP) / "other"
other.mkdir()
solo = other / "solo-model.gguf"
solo.write_bytes(b"x")
lp._GGUF_DIRS = [str(root), str(other)]
aux2 = lp.detect_aux(str(solo))
check("detect_aux: no aux -> None", aux2 == {"mmproj": None, "mtp": None}, str(aux2))

# ---- launch command construction (spawn + probe monkeypatched) ----
captured = []


class FakeProc:
    pid = 4242

    def poll(self):
        return None


def fake_spawn(name, cmd, cwd=None):
    captured.append(cmd)
    return FakeProc()


def fake_probe(url, timeout_s=20, first_contact_s=10):
    # the adoption probe (first_contact_s=0) must say "nothing there" so the
    # launch actually spawns; the post-spawn probe says ok.
    if first_contact_s == 0:
        return {"ok": False}
    return {"ok": True, "models": ["gemma-4-E2B-it-Q4_K_M.gguf"]}


lp._spawn = fake_spawn
lp._probe = fake_probe
lp._reclaim_stale = lambda *a, **k: False
lp._spawned.clear()

# toggles on (default) -> both flags
store.set_setting("launch_llamacpp_mmproj", "1")
store.set_setting("launch_llamacpp_mtp", "1")
captured.clear()
res = lp.launch("llamacpp", gguf=str(model), ctx=8192)
cmd = captured[-1] if captured else []
check("launch ok", res.get("ok") is True, str(res)[:120])
check("cmd has --mmproj", "--mmproj" in cmd and str(mmproj) in cmd, str(cmd))
check("cmd has --spec-type draft-mtp", "--spec-type" in cmd and "draft-mtp" in cmd, str(cmd))
check("cmd has --spec-draft-model", "--spec-draft-model" in cmd and str(mtp) in cmd, str(cmd))
check("cmd has --jinja", "--jinja" in cmd, str(cmd))
check("res.aux reports both", res.get("aux", {}).get("mmproj") == str(mmproj) and res.get("aux", {}).get("mtp") == str(mtp), str(res.get("aux")))

# toggles off -> neither flag
store.set_setting("launch_llamacpp_mmproj", "0")
store.set_setting("launch_llamacpp_mtp", "0")
lp._spawned.clear()
captured.clear()
res = lp.launch("llamacpp", gguf=str(model), ctx=8192)
cmd = captured[-1] if captured else []
check("toggles off: no --mmproj", "--mmproj" not in cmd, str(cmd))
check("toggles off: no --spec-type", "--spec-type" not in cmd, str(cmd))
check("toggles off: res.aux empty", res.get("aux") == {}, str(res.get("aux")))

# mmproj on, mtp off -> only mmproj
store.set_setting("launch_llamacpp_mmproj", "1")
store.set_setting("launch_llamacpp_mtp", "0")
lp._spawned.clear()
captured.clear()
res = lp.launch("llamacpp", gguf=str(model), ctx=8192)
cmd = captured[-1] if captured else []
check("mmproj only: --mmproj present, no --spec-type", "--mmproj" in cmd and "--spec-type" not in cmd, str(cmd))

# options() exposes aux + toggles
opts = lp.options()
ll = opts.get("llamacpp", {})
check("options: aux map has the model", str(model) in (ll.get("aux") or {}), str(list((ll.get("aux") or {}).keys())))
check("options: toggles exposed", "mmproj_enabled" in ll and "mtp_enabled" in ll, str(ll.keys()))
check("options: ggufs exclude aux", str(mmproj) not in ll.get("ggufs", []) and str(mtp) not in ll.get("ggufs", []))

# ---- Qwen4 Engram (per-layer n-gram embedding) detection + lazy flags ----
import struct as _struct

q4dir = Path(TMP) / "qwen4"
q4dir.mkdir()
q4 = q4dir / "Qwen4-35B-A3B-Q4_K_M.gguf"
with open(q4, "wb") as f:
    f.write(b"GGUF" + _struct.pack("<I", 3) + _struct.pack("<QQ", 0, 5))
    for k, v in ((b"general.architecture", b"qwen4"), (b"qwen4.context_length", 1048576),
                 (b"qwen4.embedding_length", 4096), (b"qwen4.vocab_size", 151936),
                 (b"qwen4.block_count", 48)):
        f.write(_struct.pack("<Q", len(k)) + k)
        if isinstance(v, bytes):
            f.write(_struct.pack("<I", 8) + _struct.pack("<Q", len(v)) + v)
        else:
            f.write(_struct.pack("<I", 4) + _struct.pack("<I", v))
lp._GGUF_DIRS = [str(root), str(q4dir)]

eng = lp.engram_info(str(q4))
check("engram: qwen4 arch detected", eng.get("detected") is True, str(eng))
check("engram: arch reported", eng.get("arch") == "qwen4", str(eng))
check("engram: size hint > 0", eng.get("table_gib", 0) > 0, str(eng))
check("engram: gemma model not detected", lp.engram_info(str(model)).get("detected") is False, str(lp.engram_info(str(model))))
check("engram: non-gguf -> not detected", lp.engram_info(__file__).get("detected") is False)

# launch with engram on -> mmap + lazy-mode flags
store.set_setting("launch_llamacpp_mmproj", "0")
store.set_setting("launch_llamacpp_mtp", "0")
store.set_setting("launch_llamacpp_engram", "1")
lp._spawned.clear()
captured.clear()
res = lp.launch("llamacpp", gguf=str(q4), ctx=8192)
cmd = captured[-1] if captured else []
check("engram on: --load-mode mmap", "--load-mode" in cmd and "mmap" in cmd, str(cmd))
check("engram on: --lazy-mode on", "--lazy-mode" in cmd and "on" in cmd, str(cmd))
check("engram on: res.aux reports engram", res.get("aux", {}).get("engram") == "lazy", str(res.get("aux")))

# launch with engram off -> no lazy flags
store.set_setting("launch_llamacpp_engram", "0")
lp._spawned.clear()
captured.clear()
res = lp.launch("llamacpp", gguf=str(q4), ctx=8192)
cmd = captured[-1] if captured else []
check("engram off: no --lazy-mode", "--lazy-mode" not in cmd, str(cmd))
check("engram off: no --load-mode", "--load-mode" not in cmd, str(cmd))

# a non-qwen4 model never gets the lazy flags even with the toggle on
store.set_setting("launch_llamacpp_engram", "1")
lp._spawned.clear()
captured.clear()
res = lp.launch("llamacpp", gguf=str(model), ctx=8192)
cmd = captured[-1] if captured else []
check("engram toggle on but gemma model: no --lazy-mode", "--lazy-mode" not in cmd, str(cmd))

# options() exposes engram map + toggle
opts = lp.options()
ll = opts.get("llamacpp", {})
check("options: engram map has the qwen4 model", str(q4) in (ll.get("engram") or {}), str(list((ll.get("engram") or {}).keys())))
check("options: engram_enabled exposed", "engram_enabled" in ll, str(ll.keys()))

import shutil
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAIL: {fails}'}")
sys.exit(1 if fails else 0)
