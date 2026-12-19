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

import shutil
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAIL: {fails}'}")
sys.exit(1 if fails else 0)
