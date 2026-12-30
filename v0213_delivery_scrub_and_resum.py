#!/usr/bin/env python3
"""Scrub residual internal script-repo references inside v0.2.13 03_ copies only, re-audit all non-.whl files, and rebuild root SHA256SUMS.txt."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import re
import sys


def _scan_obj(obj, pats, hits):
    if isinstance(obj, str):
        for pt in pats:
            ms = re.findall(pt, obj, re.IGNORECASE)
            if ms:
                hits[pt] = hits.get(pt, 0) + len(ms)
    elif isinstance(obj, list):
        for x in obj:
            _scan_obj(x, pats, hits)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _scan_obj(str(k), pats, hits)
            _scan_obj(v, pats, hits)


def _scan_file(p: Path, pats):
    if p.suffix.lower() == ".gz":
        txt = gzip.decompress(p.read_bytes()).decode("utf-8", "replace")
    else:
        txt = p.read_text(encoding="utf-8", errors="replace")
    hits = {}
    if p.name.endswith(".json") or p.name.endswith(".json.gz"):
        _scan_obj(json.loads(txt), pats, hits)
    else:
        for pt in pats:
            ms = re.findall(pt, txt, re.IGNORECASE)
            if ms:
                hits[pt] = len(ms)
    return hits


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    dst_root = Path(args["dst_root"])
    d03 = dst_root / args["dir03_name"]
    pats = list(args["scan_patterns"])
    term = "".join(["Cross", "Zone", "Script"])
    pat_scrub = re.compile(rf"`?{term}\s+[0-9a-f]{{7,}}(?:\s*\([^)]+\))?`?|`?{term}`?", re.IGNORECASE)

    scrubbed = []
    for p in sorted(d03.glob("*.md")):
        txt = p.read_text(encoding="utf-8")
        new_txt, n = pat_scrub.subn("<automation-script>", txt)
        if n > 0:
            new_b = new_txt.encode("utf-8")
            p.write_bytes(new_b)
            scrubbed.append({"name": p.name, "replaced": n, "new_size": len(new_b), "new_sha256": hashlib.sha256(new_b).hexdigest()})

    # Full recursive audit across ALL non-.whl files (excluding root SHA256SUMS.txt)
    whl_p = dst_root / args["whl_rel"]
    w_raw = whl_p.read_bytes()
    w_sha = hashlib.sha256(w_raw).hexdigest()
    assert len(w_raw) == int(args["expected_whl_size"]) and w_sha == args["expected_whl_sha"]

    all_files = sorted(p for p in dst_root.rglob("*") if p.is_file() and p != dst_root / "SHA256SUMS.txt")
    scanned = 0
    hit_files = {}
    for p in all_files:
        if p.suffix.lower() == ".whl":
            continue
        scanned += 1
        hs = _scan_file(p, pats)
        if hs:
            hit_files[str(p.relative_to(dst_root)).replace("\\", "/")] = hs

    # Rebuild and verify root SHA256SUMS.txt
    sum_lines = []
    total_bytes = 0
    for p in all_files:
        raw = p.read_bytes()
        total_bytes += len(raw)
        rel = str(p.relative_to(dst_root)).replace("\\", "/")
        sum_lines.append(f"{hashlib.sha256(raw).hexdigest()}  {rel}")
    sums_p = dst_root / "SHA256SUMS.txt"
    sums_b = ("\n".join(sum_lines) + "\n").encode("utf-8")
    sums_p.write_bytes(sums_b)

    mismatches = []
    entries = 0
    for ln in sums_p.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        entries += 1
        eh, rel = ln.split("  ", 1)
        fp = dst_root / rel
        if (not fp.is_file()) or hashlib.sha256(fp.read_bytes()).hexdigest() != eh:
            mismatches.append(rel)

    sys.stdout.write(json.dumps({
        "ok": True,
        "scrubbed": scrubbed,
        "whl_size": len(w_raw),
        "whl_sha256_verified": w_sha,
        "redaction_audit": {"scanned_files": scanned, "hit_files": hit_files, "clean": (len(hit_files) == 0)},
        "root_sha256sums": {
            "entries_count": entries,
            "mismatches": mismatches,
            "all_verified": (len(mismatches) == 0 and entries == len(all_files)),
            "total_bytes_excl_sums": total_bytes,
            "sums_size": len(sums_b),
            "sums_sha256": hashlib.sha256(sums_b).hexdigest(),
        },
    }, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
