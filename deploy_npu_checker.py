#!/usr/bin/env python3
"""Install check_npu_idle.py and worker_info.json into D:\\4_脚本工具 and run it."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))

    target_dir = Path(args["target_dir"])
    target_dir.mkdir(parents=True, exist_ok=True)

    src_script = Path(__file__).resolve().parent / "check_npu_idle.py"
    dst_script = target_dir / "check_npu_idle.py"
    shutil.copyfile(src_script, dst_script)

    dst_cfg = target_dir / "worker_info.json"
    dst_cfg.write_text(json.dumps(args["worker_info"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Run the installed script directly to verify end-to-end and get current NPU idle count
    p_short = subprocess.run([sys.executable, str(dst_script)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    p_detail = subprocess.run([sys.executable, str(dst_script), "--detail"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)

    if p_short.returncode != 0 or p_detail.returncode != 0:
        sys.stderr.write(json.dumps({
            "installed_script": str(dst_script),
            "installed_config": str(dst_cfg),
            "short_rc": p_short.returncode,
            "short_err": p_short.stderr.strip()[-400:],
            "detail_rc": p_detail.returncode,
            "detail_err": p_detail.stderr.strip()[-400:],
        }, ensure_ascii=False) + "\n")
        return 1

    print(json.dumps({
        "ok": True,
        "installed_script": str(dst_script),
        "installed_config": str(dst_cfg),
        "default_output": p_short.stdout.strip(),
        "detail_output": p_detail.stdout.strip(),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
