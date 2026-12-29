#!/usr/bin/env python3
"""Read status.json, worker.log tail, and n3_result.json from a green-local work_dir with zero stderr."""

import argparse
import json
import os
from pathlib import Path
import sys


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    wd = Path(args["work_dir"])
    mode = args.get("mode", "status")
    if mode == "result_n3":
        p = wd / "n3_result.json"
        if p.is_file():
            raw = json.dumps(json.loads(p.read_text(encoding="utf-8")), ensure_ascii=True, separators=(",", ":"))
            sys.stdout.write(raw[:28000] + "\n")
        else:
            sys.stdout.write("{}\n")
        return 0
    if mode == "result_n1n2a":
        p = wd / "n12_result.json"
        if p.is_file():
            raw = json.dumps(json.loads(p.read_text(encoding="utf-8")), ensure_ascii=True, separators=(",", ":"))
            sys.stdout.write(raw[:28000] + "\n")
        else:
            sys.stdout.write("{}\n")
        return 0
    st = json.loads((wd / "status.json").read_text(encoding="utf-8")) if (wd / "status.json").is_file() else {}
    tail = (wd / "worker.log").read_text(encoding="utf-8", errors="replace").splitlines()[-10:] if (wd / "worker.log").is_file() else []
    n3_p = wd / "n3_result.json"
    sys.stdout.write(json.dumps({
        "status": st,
        "n3_exists": n3_p.is_file(),
        "n3_bytes": n3_p.stat().st_size if n3_p.is_file() else 0,
        "log_tail": tail,
    }, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
