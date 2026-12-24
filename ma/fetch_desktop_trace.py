#!/usr/bin/env python3
"""Read cleaned T1024_rank0000_trace_c1_best_wqe1_f5e6365.json from green Desktop,
return gzip+base64 plus exact per-expert block timeline summary."""

from __future__ import annotations

import base64
import gzip
import json
from pathlib import Path


def main() -> int:
    p = Path.home() / "Desktop" / "T1024_rank0000_trace_c1_best_wqe1_f5e6365.json"
    if not p.is_file():
        print(json.dumps({"ok": False, "err": f"not found: {p}"}))
        return 0
    raw = p.read_bytes()
    gz_b64 = base64.b64encode(gzip.compress(raw, compresslevel=9)).decode("ascii")
    print(json.dumps({
        "ok": True,
        "green_path": str(p),
        "raw_bytes": len(raw),
        "gz_b64_bytes": len(gz_b64),
        "gz_b64": gz_b64,
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
