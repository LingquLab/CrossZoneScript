#!/usr/bin/env python3
"""Read cleaned T1024_rank0000_trace_p2_packed_defer_c512_6fce051.json from green Desktop."""

from __future__ import annotations

import base64
import gzip
import json
from pathlib import Path


def main() -> int:
    p = Path.home() / "Desktop" / "T1024_rank0000_trace_p2_packed_defer_c512_6fce051.json"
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
