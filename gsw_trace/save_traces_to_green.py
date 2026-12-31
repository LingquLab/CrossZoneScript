#!/usr/bin/env python3
import json
import shutil
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent
DST_DIR = Path(r"D:\ChenBohao\10-MegaMoe\01-Result\20261231_1144_gsw_ideal_L6_f1_1d603_2d600_profile")
FILES = [
    "chrome_trace_1d_stl_str_603us.json",
    "chrome_trace_2d_rw_str_600us.json",
    "README.md",
]

DST_DIR.mkdir(parents=True, exist_ok=True)
saved = []
for name in FILES:
    src = SRC_DIR / name
    dst = DST_DIR / name
    shutil.copy2(src, dst)
    saved.append({"file": str(dst), "bytes": dst.stat().st_size})

print(json.dumps({"ok": True, "dst_dir": str(DST_DIR), "saved": saved}, ensure_ascii=False))
