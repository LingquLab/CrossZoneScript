#!/usr/bin/env python3
"""Read a cleaned trace JSON from green Desktop and return gzip+base64."""

from __future__ import annotations

import base64
import gzip
import json
from pathlib import Path
import sys


def main() -> int:
    name = "T1024_rank0000_trace_rx2_decoup_c32_r4_05bbb25.json"
    if len(sys.argv) > 1 and sys.argv[1]:
        name = sys.argv[1]
    p = Path.home() / "Desktop" / name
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
