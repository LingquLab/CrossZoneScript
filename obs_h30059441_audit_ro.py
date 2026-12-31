#!/usr/bin/env python3
"""Strictly read-only OBS audit of obs://s3-asset-g-ma-hlge-infra-training/h30059441/ (zero writes, zero NPU, zero credential output)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE_OBS = r'''#!/usr/bin/env python3
import collections, json, os, re, shutil, subprocess, sys
from pathlib import Path

os.environ["ASCEND_VISIBLE_DEVICES"] = ""
os.environ["CUDA_VISIBLE_DEVICES"] = ""

BUCKET_URI = sys.argv[1]  # e.g. obs://bucket/prefix/
m = re.match(r"^obs://([^/]+)/(.*)$", BUCKET_URI)
assert m, "invalid obs uri"
bucket, prefix = m.group(1), m.group(2).lstrip("/")
if prefix and not prefix.endswith("/"):
    prefix += "/"

tools = {
    "obsutil": shutil.which("obsutil") or ("/usr/local/bin/obsutil" if Path("/usr/local/bin/obsutil").is_file() else None),
    "has_moxing": False,
    "has_obs_sdk": False,
    "uid": os.getuid(),
    "host": os.uname().nodename.split(".")[0],
}
try:
    import obs  # noqa: F401
    tools["has_obs_sdk"] = True
except Exception:
    pass
try:
    import moxing as mox
    tools["has_moxing"] = True
except Exception:
    pass

# Try obsutil first (read-only ls), else moxing ObsClient / list_directory
entries = []  # list of (rel_path, size_bytes, mtime_str)
method = None
truncated = False
err_notes = []

def _add_agg(agg, key, sz, mt, rel):
    d = agg.get(key)
    if d is None:
        agg[key] = [1, sz, mt or "", mt or "", [rel]]
    else:
        d[0] += 1
        d[1] += sz
        if mt and (not d[2] or mt < d[2]): d[2] = mt
        if mt and (not d[3] or mt > d[3]): d[3] = mt
        if len(d[4]) < 5: d[4].append(rel)

if tools["has_moxing"]:
    try:
        # Use underlying read-only moxing obs client listObjects pagination (fast, never prints creds!)
        mox.file.shift("os", "mox") if False else None
        cli = None
        for attr in ("_obs_client", "obs_client"):
            if hasattr(mox.file, attr):
                cli = getattr(mox.file, attr)
                break
        if cli is None:
            from moxing.framework.file import file_io as _fio
            for fn_name in ("_get_obs_client", "get_obs_client"):
                if hasattr(_fio, fn_name):
                    cli = getattr(_fio, fn_name)()
                    break
            if cli is None and hasattr(_fio, "_obs_handler"):
                cli = getattr(_fio._obs_handler, "obs_client", None)
        if cli is not None and hasattr(cli, "listObjects"):
            method = "moxing_listObjects"
            marker = None
            while True:
                resp = cli.listObjects(bucketName=bucket, prefix=prefix, marker=marker, max_keys=1000)
                if getattr(resp, "status", 0) >= 300:
                    err_notes.append(f"listObjects status={getattr(resp, 'status', None)} code={getattr(resp, 'errorCode', None)}")
                    method = None
                    entries.clear()
                    break
                body = getattr(resp, "body", None)
                contents = getattr(body, "contents", None) or []
                for obj in contents:
                    k = str(getattr(obj, "key", ""))
                    if not k or k.endswith("/"):
                        continue
                    rel = k[len(prefix):] if k.startswith(prefix) else k
                    sz = int(getattr(obj, "size", 0) or 0)
                    mt = str(getattr(obj, "lastModified", "") or "")
                    entries.append((rel, sz, mt))
                    if len(entries) >= 300000:
                        truncated = True
                        break
                if truncated or not getattr(body, "is_truncated", False):
                    break
                nxt = getattr(body, "next_marker", None)
                if not nxt and contents:
                    nxt = getattr(contents[-1], "key", None)
                if not nxt or nxt == marker:
                    break
                marker = nxt
        else:
            err_notes.append("moxing_client_not_found")
    except Exception as exc:
        err_notes.append(f"mox_listObjects:{type(exc).__name__}:{str(exc)[:100]}")
        method = None
        entries.clear()

if method is None and tools["has_moxing"]:
    try:
        # Fallback: mox.file.walk (pure read-only) or list_directory
        method = "moxing_walk"
        # Check top-level first to verify access
        top = mox.file.list_directory(BUCKET_URI, recursive=False)
        for root, dirs, files in mox.file.walk(BUCKET_URI):
            r_clean = root.rstrip("/") + "/"
            base_rel = r_clean[len(BUCKET_URI):] if r_clean.startswith(BUCKET_URI) else ""
            for fn in files:
                rel = base_rel + fn
                full = r_clean + fn
                try:
                    st = mox.file.stat(full)
                    sz = int(getattr(st, "length", 0) or 0)
                    mt_ts = getattr(st, "mtime_nsec", None)
                    mt = ""
                    if mt_ts:
                        import datetime
                        mt = datetime.datetime.fromtimestamp(mt_ts / 1e9).strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    sz, mt = 0, ""
                entries.append((rel, sz, mt))
                if len(entries) >= 20000:
                    truncated = True
                    break
            if truncated:
                break
        if not entries and top:
            err_notes.append(f"top_count={len(top)} sample={top[:5]}")
    except Exception as exc:
        err_notes.append(f"mox_walk:{type(exc).__name__}:{str(exc)[:120]}")
        method = None
        entries.clear()

if method is None and tools["obsutil"]:
    try:
        method = "obsutil_ls"
        # strictly read-only obsutil ls -limit=300000
        r = subprocess.run([tools["obsutil"], "ls", BUCKET_URI, "-limit=200000"], capture_output=True, text=True, timeout=180)
        if r.returncode != 0:
            err_notes.append(f"obsutil_rc={r.returncode} err={(r.stderr or r.stdout or '')[:140]}")
            method = None
        else:
            # Parse obsutil ls tabular rows: key  LastModified  Size  StorageClass  ETag
            pat = re.compile(r"^(obs://\S+)\s+(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)\s+(\d+)\s+")
            for ln in (r.stdout or "").splitlines():
                lm = pat.match(ln.strip())
                if not lm:
                    continue
                k_uri, mt, sz_s = lm.group(1), lm.group(2), lm.group(3)
                if k_uri.endswith("/"):
                    continue
                rel = k_uri[len(BUCKET_URI):] if k_uri.startswith(BUCKET_URI) else k_uri
                entries.append((rel, int(sz_s), mt))
    except Exception as exc:
        err_notes.append(f"obsutil:{type(exc).__name__}:{str(exc)[:100]}")
        method = None

# Aggregate L1, L2, and big L3 (>= 50 MiB or >= 100 files)
tot_files = len(entries)
tot_bytes = sum(x[1] for x in entries)
min_mt = min((x[2] for x in entries if x[2]), default="")
max_mt = max((x[2] for x in entries if x[2]), default="")

l1_agg, l2_agg, l3_agg = {}, {}, {}
for rel, sz, mt in entries:
    parts = [p for p in rel.split("/") if p]
    k1 = parts[0] + ("/" if len(parts) > 1 else "") if parts else "(root)"
    _add_agg(l1_agg, k1, sz, mt, rel)
    if len(parts) >= 2:
        k2 = "/".join(parts[:2]) + ("/" if len(parts) > 2 else "")
        _add_agg(l2_agg, k2, sz, mt, rel)
    if len(parts) >= 3:
        k3 = "/".join(parts[:3]) + ("/" if len(parts) > 3 else "")
        _add_agg(l3_agg, k3, sz, mt, rel)

def _fmt(agg, limit=60):
    items = sorted(agg.items(), key=lambda kv: (-kv[1][1], -kv[1][0], kv[0]))
    out = []
    for k, (cnt, b, mn, mx, samps) in items[:limit]:
        out.append({
            "path": k,
            "files": cnt,
            "bytes": b,
            "mb": round(b / (1024 * 1024), 2),
            "min_mtime": mn[:19],
            "max_mtime": mx[:19],
            "samples": [s[len(k):] if s.startswith(k) else s for s in samps][:5],
        })
    return out, len(items)

l1_out, l1_total = _fmt(l1_agg, 50)
l2_out, l2_total = _fmt(l2_agg, 100)
big_l2_prefixes = {k for k, v in l2_agg.items() if v[1] >= 50 * 1024 * 1024 or v[0] >= 100}
l3_filtered = {k: v for k, v in l3_agg.items() if any(k.startswith(p) for p in big_l2_prefixes)}
l3_out, l3_total = _fmt(l3_filtered, 80)

res = {
    "tools": tools,
    "uri": BUCKET_URI,
    "method": method,
    "truncated": truncated,
    "err_notes": err_notes,
    "total_files": tot_files,
    "total_bytes": tot_bytes,
    "total_mb": round(tot_bytes / (1024 * 1024), 2),
    "total_gb": round(tot_bytes / (1024 ** 3), 3),
    "min_mtime": min_mt[:19],
    "max_mtime": max_mt[:19],
    "l1_total": l1_total,
    "l1": l1_out,
    "l2_total": l2_total,
    "l2": l2_out,
    "l3_total": l3_total,
    "l3": l3_out,
}
# Keep envelope < 28 KB
if len(json.dumps(res)) > 26000:
    res["l3"] = res["l3"][:35]
if len(json.dumps(res)) > 26000:
    res["l2"] = res["l2"][:50]
print("BOBS")
print(json.dumps(res))
print("EOBS")
'''


def _clean(t: object, lim: int = 260) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["peer_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=20",
        "-o", "LogLevel=ERROR",
    ]
    r = subprocess.run(
        [ssh_bin, *opts, f"{args['peer_user']}@{args['entry_host']}", f"{args['python_bin']} -B - {shlex.quote(args['obs_uri'])}"],
        input=REMOTE_OBS.encode("utf-8"), capture_output=True, timeout=300, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BOBS\n" in so and "\nEOBS" in so:
        sys.stdout.write(so.split("BOBS\n", 1)[1].split("\nEOBS", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 260), "tail": _clean(so[-260:], 260)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
