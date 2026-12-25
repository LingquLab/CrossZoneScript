#!/usr/bin/env python3
"""Quick read-only check of green r3 work directory and active python processes."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        wd = Path(args["work_dir"])
        out = {"work_exists": wd.exists(), "files": [], "shards_count": 0, "shards_bytes": 0}
        if wd.exists():
            for p in sorted(wd.iterdir()):
                if p.is_file():
                    out["files"].append([p.name, p.stat().st_size])
            sd = wd / "shards"
            if sd.is_dir():
                sh = list(sd.iterdir())
                out["shards_count"] = len(sh)
                out["shards_bytes"] = sum(p.stat().st_size for p in sh if p.is_file())
        ps = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'python' -and $_.CommandLine -match 'r3_analyze|tilexr-r3' } | Select-Object ProcessId,CreationDate,WorkingSetSize | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=15, creationflags=NO_WIN,
        )
        out["procs"] = ps.stdout.strip()[:1000]
        sys.stdout.write(json.dumps(out, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": str(exc)[:300]}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
