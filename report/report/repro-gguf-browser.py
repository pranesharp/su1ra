"""GGUF file browser harness (drives/folders/search + picked-file info).

Covers: browse_dir (roots, dirs, .gguf files with size + kind, parent,
error on a non-folder), search_ggufs (recursive, query filter, limit,
skips hidden dirs), gguf_info (aux/engram/context for a picked file) and
the three routes /api/provider/gguf/{browse,search,info}.

Run:  XDG_DATA_HOME=$(mktemp -d) APPDATA=$(mktemp -d) .venv/Scripts/python.exe report/report/repro-gguf-browser.py
"""
import os
import sys
import tempfile
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="su1ra-gguf-browser-")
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

# ---- a fake drive layout ----
root = Path(TMP) / "drive"
(root / "models" / "qwen").mkdir(parents=True)
(root / "models" / "gemma").mkdir(parents=True)
(root / ".hidden").mkdir(parents=True)
a = root / "models" / "qwen" / "Qwen4-35B-A3B-Q4_K_M.gguf"
b = root / "models" / "gemma" / "gemma-4-E2B-it-Q4_K_M.gguf"
mm = root / "models" / "gemma" / "mmproj-BF16.gguf"
for p in (a, b, mm):
    p.write_bytes(b"x" * 10)
(root / ".hidden" / "secret.gguf").write_bytes(b"x")
(root / "notes.txt").write_text("hi")

# ---- roots ----
br = lp.browse_dir(None)
check("browse(None): roots non-empty", len(br["roots"]) >= 1, str(br["roots"]))
check("browse(None): no dirs/files", br["dirs"] == [] and br["files"] == [])

# ---- browse a folder ----
br = lp.browse_dir(str(root))
check("browse: path echoed", br["path"] == str(root.resolve()), br["path"])
check("browse: dirs listed", [d["name"] for d in br["dirs"]] == [".hidden", "models"], str(br["dirs"]))
check("browse: no .gguf at top", br["files"] == [], str(br["files"]))
check("browse: parent set", br["parent"] == str(root.resolve().parent), str(br["parent"]))

br = lp.browse_dir(str(root / "models" / "gemma"))
names = [f["name"] for f in br["files"]]
check("browse: gguf files listed", names == ["gemma-4-E2B-it-Q4_K_M.gguf", "mmproj-BF16.gguf"], str(names))
kinds = {f["name"]: f["kind"] for f in br["files"]}
check("browse: kind classified", kinds.get("mmproj-BF16.gguf") == "mmproj" and kinds.get("gemma-4-E2B-it-Q4_K_M.gguf") == "model", str(kinds))
check("browse: size reported", all(f["size"] == 10 for f in br["files"]), str(br["files"]))

br = lp.browse_dir(str(root / "nope"))
check("browse: non-folder -> error", "error" in br, str(br.get("error")))

# ---- recursive search ----
sr = lp.search_ggufs(str(root))
paths = sorted(r["path"] for r in sr["results"])
check("search: finds all ggufs recursively", len(paths) == 3 and str(a) in paths and str(b) in paths and str(mm) in paths, str(paths))
check("search: skips hidden dirs", not any(".hidden" in p for p in paths), str(paths))
check("search: query filters by filename", [r["name"] for r in lp.search_ggufs(str(root), "qwen")["results"]] == ["Qwen4-35B-A3B-Q4_K_M.gguf"])
check("search: limit truncates", lp.search_ggufs(str(root), "", limit=1)["truncated"] is True)
check("search: empty root -> empty", lp.search_ggufs("")["results"] == [])

# ---- info for a picked file ----
info = lp.gguf_info(str(b))
check("info: path/name/size", info.get("name") == b.name and info.get("size") == 10, str(info)[:120])
check("info: aux mmproj found", (info.get("aux") or {}).get("mmproj") == str(mm), str(info.get("aux")))
check("info: engram not detected on gemma", (info.get("engram") or {}).get("detected") is False, str(info.get("engram")))
check("info: missing file -> error", "error" in lp.gguf_info(str(root / "nope.gguf")))

# ---- routes ----
from fastapi.testclient import TestClient
import main
client = TestClient(main.app)

r = client.get("/api/provider/gguf/browse")
check("route browse: roots", r.status_code == 200 and len(r.json().get("roots", [])) >= 1)
r = client.get("/api/provider/gguf/browse", params={"path": str(root / "models" / "gemma")})
check("route browse: files", r.status_code == 200 and len(r.json().get("files", [])) == 2, str(r.json())[:120])
r = client.get("/api/provider/gguf/search", params={"root": str(root), "q": "gemma"})
check("route search: filtered", r.status_code == 200 and [x["name"] for x in r.json().get("results", [])] == ["gemma-4-E2B-it-Q4_K_M.gguf"], str(r.json())[:160])
r = client.get("/api/provider/gguf/info", params={"path": str(b)})
check("route info: aux + engram", r.status_code == 200 and r.json().get("aux", {}).get("mmproj") == str(mm) and "engram" in r.json(), str(r.json())[:160])

import shutil
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAIL: {fails}'}")
sys.exit(1 if fails else 0)
