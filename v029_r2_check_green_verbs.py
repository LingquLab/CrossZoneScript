#!/usr/bin/env python3
"""Read wheel025 provenance and check green workspace dirs for cached rdma-core-devel RPM or verbs headers."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import warnings

warnings.simplefilter("ignore")


def _redact(s: str) -> str:
    s = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<IP>", s)
    return s


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
    w25 = Path(args["w25_dir"])
    out = {}
    for fn in ("SOURCE_PROVENANCE.json", "BUILD_START.log", "PREP_READ.log", "RELOCATE.log"):
        p = w25 / fn
        if p.is_file():
            txt = p.read_text(encoding="utf-8", errors="replace")
            hits = [ _redact(l)[:180] for l in txt.splitlines() if any(k in l.lower() for k in ("verb", "rdma", "rpm", "ofed", "mirror", "http", "download", "sdk", "cpio", "dpkg", "tar")) ]
            out[fn] = hits[:20] if hits else [_redact(txt[:300])]
    # List w25 dir remaining entries beyond [:25]
    if w25.is_dir():
        out["w25_tail"] = sorted(x.name for x in w25.iterdir())[25:60]
    # Check green stage inputs + wheel02* subdirs for *.rpm or *verbs*
    found = []
    for root_s in args["roots"]:
        rp = Path(root_s)
        if not rp.is_dir():
            continue
        for p in rp.rglob("*"):
            try:
                rel = p.relative_to(rp)
                if len(rel.parts) > 4:
                    continue
            except Exception:
                continue
            nl = p.name.lower()
            if nl.endswith(".rpm") or "verbs-sdk" in nl or nl == "verbs.h" or "rdma-core" in nl:
                found.append(str(p))
                if len(found) >= 30:
                    break
    out["found_rpm_or_verbs"] = found
    sys.stdout.write(json.dumps(out, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
