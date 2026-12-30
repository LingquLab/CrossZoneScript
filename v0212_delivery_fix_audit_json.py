#!/usr/bin/env python3
"""Redact any remaining internal port key/string in 02_/audit.json, re-verify 02_ and root SHA256SUMS.txt + full redaction audit."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import v0212_delivery_write_file as wmod


def _san(obj, pats):
    if isinstance(obj, str):
        for pat, rep in pats:
            obj = re.sub(pat, rep, obj, flags=re.IGNORECASE)
        return obj
    if isinstance(obj, list):
        return [_san(x, pats) for x in obj]
    if isinstance(obj, dict):
        return {_san(str(k), pats): _san(v, pats) for k, v in obj.items()}
    return obj


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))

    root = Path(args["dst_root"])
    d02 = root / args["dir02_name"]
    ap = d02 / "audit.json"
    obj = json.loads(ap.read_text(encoding="utf-8"))
    old_sha = hashlib.sha256(ap.read_bytes()).hexdigest()

    # Check which field(s) matched before sanitizing (redacted field path only, never value)
    match_paths = []
    scan_pats = list(args["scan_patterns"])
    def _find(x, path):
        if isinstance(x, str):
            for pt in scan_pats:
                if re.search(pt, x, re.IGNORECASE):
                    match_paths.append(f"{path}:{len(x)}")
        elif isinstance(x, list):
            for i, v in enumerate(x):
                _find(v, f"{path}[{i}]")
        elif isinstance(x, dict):
            for k, v in x.items():
                for pt in scan_pats:
                    if re.search(pt, str(k), re.IGNORECASE):
                        match_paths.append(f"{path}.<key>")
                _find(v, f"{path}.{k if not any(re.search(pt, str(k), re.IGNORECASE) for pt in scan_pats) else '<redacted_key>'}")
    _find(obj, "$")

    obj2 = _san(obj, args["rep_rules"])
    data = (json.dumps(obj2, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    ap.write_bytes(data)
    new_sha = hashlib.sha256(data).hexdigest()

    # Update 02_/SHA256SUMS.txt
    whl_name = "tilexr_straggler-0.2.12-py3-none-linux_aarch64.whl"
    rows02 = [f"{hashlib.sha256((d02 / fn).read_bytes()).hexdigest()}  {fn}" for fn in ("CMakeCache.txt", "audit.json", whl_name)]
    (d02 / "SHA256SUMS.txt").write_bytes(("\n".join(rows02) + "\n").encode("utf-8"))

    # Verify 02_/SHA256SUMS.txt
    v02_ok = all(
        hashlib.sha256((d02 / rel).read_bytes()).hexdigest() == h
        for ln in (d02 / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
        if ln.strip()
        for h, rel in [ln.split("  ", 1)]
    )

    audit = wmod._scan_dir(root, scan_pats)
    sums = wmod._gen_and_verify_sums(root)
    sys.stdout.write(json.dumps({
        "ok": True,
        "matched_fields": match_paths,
        "audit_old_sha": old_sha,
        "audit_new_size": len(data),
        "audit_new_sha": new_sha,
        "d02_sums_verified": v02_ok,
        "d02_sums_sha": hashlib.sha256((d02 / "SHA256SUMS.txt").read_bytes()).hexdigest(),
        "redaction_audit": audit,
        "root_sha256sums": {
            "entries_count": sums["entries_count"],
            "mismatches": sums["mismatches"],
            "all_verified": sums["all_verified"],
            "total_bytes_excl_sums": sums["total_bytes_excl_sums"],
            "sums_size": sums["sums_size"],
            "sums_sha256": sums["sums_sha256"],
        },
    }) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
