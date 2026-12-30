#!/usr/bin/env python3
"""Write one or more gzip+base64 verified files into green delivery root, optionally run Step 4 audit + SHA256SUMS."""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
from pathlib import Path
import re
import sys


def _scan_strings_in_obj(obj, scan_pats: list[str], fh: dict):
    if isinstance(obj, str):
        for pat in scan_pats:
            ms = re.findall(pat, obj, re.IGNORECASE)
            if ms:
                fh[pat] = fh.get(pat, 0) + len(ms)
    elif isinstance(obj, list):
        for x in obj:
            _scan_strings_in_obj(x, scan_pats, fh)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _scan_strings_in_obj(str(k), scan_pats, fh)
            _scan_strings_in_obj(v, scan_pats, fh)


def _scan_dir(root: Path, scan_pats: list[str]) -> dict:
    hits = {}
    scanned = 0
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if p.name == "SHA256SUMS.txt" and p.parent == root:
            continue
        rel = str(p.relative_to(root)).replace("\\", "/")
        fh = {}
        if p.suffix.lower() == ".json":
            _scan_strings_in_obj(json.loads(p.read_text(encoding="utf-8")), scan_pats, fh)
            scanned += 1
        elif p.name.endswith(".json.gz"):
            _scan_strings_in_obj(json.loads(gzip.decompress(p.read_bytes()).decode("utf-8")), scan_pats, fh)
            scanned += 1
        elif p.suffix.lower() in (".md", ".txt", ".csv", ".patch", ".py"):
            txt = p.read_text(encoding="utf-8", errors="replace")
            for pat in scan_pats:
                ms = re.findall(pat, txt, re.IGNORECASE)
                if ms:
                    fh[pat] = len(ms)
            scanned += 1
        else:
            continue
        if fh:
            hits[rel] = fh
    return {"scanned_files": scanned, "hit_files": hits, "clean": len(hits) == 0}


def _gen_and_verify_sums(root: Path) -> dict:
    sums_p = root / "SHA256SUMS.txt"
    rows = []
    entries = []
    total_bytes = 0
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p == sums_p:
            continue
        rel = str(p.relative_to(root)).replace("\\", "/")
        raw = p.read_bytes()
        h = hashlib.sha256(raw).hexdigest()
        rows.append(f"{h}  {rel}")
        entries.append({"rel": rel, "size": len(raw), "sha256": h})
        total_bytes += len(raw)
    sums_p.write_text("\n".join(rows) + "\n", encoding="utf-8")

    # Re-read and verify 100%
    verified = 0
    mismatches = []
    for ln in sums_p.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        exp_h, rel = ln.split("  ", 1)
        got_h = hashlib.sha256((root / rel).read_bytes()).hexdigest()
        if got_h != exp_h:
            mismatches.append(rel)
        else:
            verified += 1
    return {
        "entries_count": verified,
        "mismatches": mismatches,
        "all_verified": (len(mismatches) == 0 and verified == len(entries)),
        "total_bytes_excl_sums": total_bytes,
        "sums_size": sums_p.stat().st_size,
        "sums_sha256": hashlib.sha256(sums_p.read_bytes()).hexdigest(),
        "files": entries,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))

    root = Path(args["dst_root"])
    root.mkdir(parents=True, exist_ok=True)
    written = []
    for item in args["files"]:
        raw = gzip.decompress(base64.b64decode(item["b64"], validate=True))
        got_sha = hashlib.sha256(raw).hexdigest()
        assert len(raw) == int(item["size"]), f"size mismatch {item['rel']}: {len(raw)} vs {item['size']}"
        assert got_sha == item["sha256"], f"sha mismatch {item['rel']}: {got_sha} vs {item['sha256']}"
        dst = root / item["rel"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".tmp")
        tmp.write_bytes(raw)
        tmp.replace(dst)
        written.append({"rel": item["rel"], "size": len(raw), "sha256": got_sha})

    out = {"ok": True, "dst_root": str(root), "written": written}
    if args.get("finalize"):
        out["redaction_audit"] = _scan_dir(root, list(args["scan_patterns"]))
        out["root_sha256sums"] = _gen_and_verify_sums(root)
    sys.stdout.write(json.dumps(out) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
