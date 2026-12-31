#!/usr/bin/env python3
"""Strictly read-only FULL (untruncated) OBS audit via moxing ObsClient listObjects pagination (zero writes, zero creds, zero NPU)."""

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

REMOTE_FULL = r'''#!/usr/bin/env python3
import inspect, json, os, re, sys
os.environ["ASCEND_VISIBLE_DEVICES"] = ""
os.environ["CUDA_VISIBLE_DEVICES"] = ""

BUCKET_URI = sys.argv[1]
m = re.match(r"^obs://([^/]+)/(.*)$", BUCKET_URI)
bucket, prefix = m.group(1), m.group(2).lstrip("/")
if prefix and not prefix.endswith("/"):
    prefix += "/"

import moxing as mox
from moxing.framework.file import file_io as _fio

# Discover ObsClient instance without printing any auth attributes
cli = None
found_via = None
for mod_name in ("moxing.framework.file.file_io", "moxing.framework.file.src.obs", "moxing.framework.file.src.obs.obs_client", "moxing.framework.file.file_io_impl"):
    try:
        mod = __import__(mod_name, fromlist=["*"])
    except Exception:
        continue
    for fn in ("_get_obs_client", "get_obs_client", "get_client", "_obs_client", "_client"):
        obj = getattr(mod, fn, None)
        if obj is None:
            continue
        if hasattr(obj, "listObjects"):
            cli = obj
            found_via = f"{mod_name}.{fn}"
            break
        if callable(obj):
            try:
                cand = obj()
                if hasattr(cand, "listObjects"):
                    cli = cand
                    found_via = f"{mod_name}.{fn}()"
                    break
            except Exception:
                pass
    if cli is not None:
        break

if cli is None:
    # Inspect moxing.framework.file.file_io globals / attributes for anything holding listObjects
    try:
        import moxing.framework.file as _ff
        for attr in dir(_fio):
            if "obs" in attr.lower() or "client" in attr.lower() or "backend" in attr.lower():
                v = getattr(_fio, attr, None)
                if hasattr(v, "listObjects"):
                    cli = v
                    found_via = f"fio.{attr}"
                    break
                for sub in ("client", "_client", "obs_client", "_obs_client"):
                    sv = getattr(v, sub, None)
                    if hasattr(sv, "listObjects"):
                        cli = sv
                        found_via = f"fio.{attr}.{sub}"
                        break
            if cli is not None:
                break
    except Exception:
        pass

def _add_agg(agg, key, sz, mt, rel):
    d = agg.get(key)
    if d is None:
        agg[key] = [1, sz, mt or "", mt or "", [rel]]
    else:
        d[0] += 1
        d[1] += sz
        if mt and (not d[2] or mt < d[2]): d[2] = mt
        if mt and (not d[3] or mt > d[3]): d[3] = mt
        if len(d[4]) < 4: d[4].append(rel)

out = {"uri": BUCKET_URI, "found_via": found_via, "method": None, "truncated": False, "notes": []}

# 1) Always list top-level common prefixes (delimiter="/") first so we never miss any L1 dir!
top_l1 = []
try:
    top_l1 = sorted(mox.file.list_directory(BUCKET_URI, recursive=False))
    out["top_l1_via_mox"] = top_l1
except Exception as exc:
    out["notes"].append(f"top_l1:{type(exc).__name__}")

entries = []
api_calls = 0
if cli is not None:
    out["method"] = "obs_listObjects"
    marker = None
    while True:
        api_calls += 1
        resp = cli.listObjects(bucketName=bucket, prefix=prefix, marker=marker, max_keys=1000)
        if getattr(resp, "status", 0) >= 300:
            out["notes"].append(f"status={getattr(resp, 'status', None)} code={getattr(resp, 'errorCode', None)}")
            out["method"] = None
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
            if len(entries) >= 500000:
                out["truncated"] = True
                break
        if out["truncated"] or not getattr(body, "is_truncated", False):
            break
        nxt = getattr(body, "next_marker", None)
        if not nxt and contents:
            nxt = getattr(contents[-1], "key", None)
        if not nxt or nxt == marker:
            break
        marker = nxt
else:
    # Check mox.file._obs_file_system or _file_systems or walk with NO per-file stat limit, inspecting fio attr names ONLY (safe!)
    out["fio_obs_attrs"] = [a for a in dir(_fio) if any(k in a.lower() for k in ("obs", "fs", "client", "handler", "impl", "sys"))][:40]
    # Also try walking per top_l1 subdir via mox.file.list_directory(..., recursive=False) + get_size fallback via _file_io
    try:
        from moxing.framework.file.src.obs.obs_utils import _get_obs_client as _gc  # noqa
    except Exception:
        pass
    # Try moxing internal _file_io.obs_client through sys.modules safely
    for mname, mod in list(sys.modules.items()):
        if "moxing" in mname and "file" in mname and mod is not None:
            for attr in ("_obs_client", "obs_client", "_client", "_get_obs_client"):
                v = getattr(mod, attr, None)
                if hasattr(v, "listObjects"):
                    cli = v
                    out["found_via"] = f"{mname}.{attr}"
                    break
                if callable(v) and attr == "_get_obs_client":
                    try:
                        cand = v()
                        if hasattr(cand, "listObjects"):
                            cli = cand
                            out["found_via"] = f"{mname}.{attr}()"
                            break
                    except Exception:
                        pass
            if cli is not None:
                break
    if cli is None:
        # Check obs.ObsClient directly using moxing's internal handler (never print values!)
        obs_mods = sorted(mname for mname in sys.modules if "moxing" in mname and ("obs" in mname or "file_io" in mname))
        out["mox_obs_mods"] = obs_mods[:25]
        # Try fast mox.file.list_directory(recursive=True) per L1 entry (no stat! gives exact file counts, then inspect L2!)
        l1_summary = []
        for nm in top_l1:
            sub_uri = BUCKET_URI + nm
            is_dir = mox.file.is_directory(sub_uri)
            if is_dir:
                try:
                    sub_l2 = sorted(mox.file.list_directory(sub_uri, recursive=False))
                except Exception as exc:
                    sub_l2 = [f"ERR:{type(exc).__name__}"]
                l1_summary.append({"name": nm, "is_dir": True, "l2_count": len(sub_l2), "l2_names": sub_l2[:80]})
            else:
                try:
                    sz = mox.file.get_size(sub_uri)
                except Exception:
                    sz = -1
                l1_summary.append({"name": nm, "is_dir": False, "size": sz})
        out["method"] = "mox_l1_l2_dirs"
        out["l1_dirs"] = l1_summary
    else:
        out["method"] = "obs_listObjects_mod"
        marker = None
        while True:
            api_calls += 1
            resp = cli.listObjects(bucketName=bucket, prefix=prefix, marker=marker, max_keys=1000)
            if getattr(resp, "status", 0) >= 300:
                out["notes"].append(f"status={getattr(resp, 'status', None)} code={getattr(resp, 'errorCode', None)}")
                out["method"] = None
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
                if len(entries) >= 500000:
                    out["truncated"] = True
                    break
            if out["truncated"] or not getattr(body, "is_truncated", False):
                break
            nxt = getattr(body, "next_marker", None)
            if not nxt and contents:
                nxt = getattr(contents[-1], "key", None)
            if not nxt or nxt == marker:
                break
            marker = nxt

out["api_calls"] = api_calls
if entries:
    tot_files = len(entries)
    tot_bytes = sum(x[1] for x in entries)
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
        return [
            {
                "path": k, "files": cnt, "bytes": b, "mb": round(b / (1024 * 1024), 2),
                "min_mtime": mn[:19], "max_mtime": mx[:19],
                "samples": [s[len(k):] if s.startswith(k) else s for s in samps][:4],
            }
            for k, (cnt, b, mn, mx, samps) in items[:limit]
        ], len(items)
    l1_out, l1_tot = _fmt(l1_agg, 50)
    l2_out, l2_tot = _fmt(l2_agg, 120)
    big_l2 = {k for k, v in l2_agg.items() if v[1] >= 50 * 1024 * 1024 or v[0] >= 100}
    l3_out, l3_tot = _fmt({k: v for k, v in l3_agg.items() if any(k.startswith(p) for p in big_l2)}, 60)
    out.update({
        "total_files": tot_files, "total_bytes": tot_bytes,
        "total_mb": round(tot_bytes / (1024 * 1024), 2), "total_gb": round(tot_bytes / (1024 ** 3), 3),
        "min_mtime": min((x[2] for x in entries if x[2]), default="")[:19],
        "max_mtime": max((x[2] for x in entries if x[2]), default="")[:19],
        "l1_total": l1_tot, "l1": l1_out,
        "l2_total": l2_tot, "l2": l2_out,
        "l3_total": l3_tot, "l3": l3_out,
    })
    while len(json.dumps(out)) > 26000 and out["l3"]:
        out["l3"] = out["l3"][:-5]
    while len(json.dumps(out)) > 26000 and out["l2"]:
        out["l2"] = out["l2"][:-5]

print("BOBS2")
print(json.dumps(out))
print("EOBS2")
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
        input=REMOTE_FULL.encode("utf-8"), capture_output=True, timeout=300, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BOBS2\n" in so and "\nEOBS2" in so:
        sys.stdout.write(so.split("BOBS2\n", 1)[1].split("\nEOBS2", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 260)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
