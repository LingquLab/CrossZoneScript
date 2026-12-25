#!/usr/bin/env python3
"""Generic read-only green resource check and fast CPU-only OBS directory listing for r3 analysis."""

from __future__ import annotations

import argparse
import ctypes
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

OBS_PROBE_PY = r'''import json, os, shutil, subprocess, sys

obs_uri = sys.argv[1]
out = {
    "host": os.uname().nodename,
    "obsutil": shutil.which("obsutil") or "",
    "moxing": False,
}
try:
    tgt = "/mnt/sfsturbo" if os.path.isdir("/mnt/sfsturbo") else "/tmp"
    st = os.statvfs(tgt)
    out["stage_mount"] = tgt
    out["stage_free_gb"] = round((st.f_bavail * st.f_frsize) / (1024**3), 1)
except Exception:
    pass

py_ok = None
for cand in [sys.executable, "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11", "/modelarts/authoring/notebook-conda/envs/jp4/bin/python", "/home/ma-user/anaconda3/bin/python3"]:
    if not os.path.isfile(cand):
        continue
    try:
        r = subprocess.run([cand, "-B", "-c", "import moxing; print('MOX_OK')"], capture_output=True, text=True, timeout=15)
        if "MOX_OK" in (r.stdout or ""):
            py_ok = cand
            out["moxing"] = True
            out["mox_py"] = cand
            break
    except Exception:
        continue

if py_ok:
    list_code = (
        "import json, re, sys\n"
        "from concurrent.futures import ThreadPoolExecutor\n"
        "import moxing as mox\n"
        "uri = sys.argv[1].rstrip('/') + '/'\n"
        "top = sorted(mox.file.list_directory(uri, recursive=False))\n"
        "sub_dirs = [t for t in top if not t.endswith('.log') and not t.endswith('.txt')]\n"
        "# Check if capture files live directly under uri or inside a subdir\n"
        "scan_uri = uri\n"
        "m = re.match(r'^obs://([^/]+)/(.+)$', uri)\n"
        "bucket, prefix = m.group(1), m.group(2)\n"
        "cats = {'probe': [0,0], 'clock': [0,0], 'manifest': [0,0], 'batch0': [0,0], 'other': [0,0]}\n"
        "samples = {'probe': [], 'other': [], 'manifest': []}\n"
        "ranks = set()\n"
        "total_bytes = 0\n"
        "used_fast = False\n"
        "try:\n"
        "  from moxing.framework.file import file_io\n"
        "  # Use underlying OBS client listObjects for single-pass key+size!\n"
        "  entries = []\n"
        "  obs_c = file_io._get_obs_client() if hasattr(file_io, '_get_obs_client') else mox.file._obs_client\n"
        "  marker = None\n"
        "  while True:\n"
        "    resp = obs_c.listObjects(bucket, prefix=prefix, max_keys=1000, marker=marker)\n"
        "    if resp.status >= 300: raise RuntimeError(f'obs_{resp.status}')\n"
        "    contents = resp.body.contents or []\n"
        "    for it in contents:\n"
        "      entries.append((it.key[len(prefix):], int(it.size)))\n"
        "    if not resp.body.is_truncated:\n"
        "      break\n"
        "    marker = resp.body.next_marker or (contents[-1].key if contents else None)\n"
        "  used_fast = True\n"
        "except Exception as exc:\n"
        "  fast_err = str(exc)[:120]\n"
        "  entries = [(r, -1) for r in mox.file.list_directory(uri, recursive=True) if not r.endswith('/')]\n"
        "for rel, sz in entries:\n"
        "  if sz < 0: sz = 0\n"
        "  total_bytes += sz\n"
        "  name = rel.rsplit('/', 1)[-1]\n"
        "  mr = re.search(r'(?:^|/)rank(\\d+)(?:/|$)', rel)\n"
        "  if mr: ranks.add(int(mr.group(1)))\n"
        "  if name.startswith('hccl_probe.'):\n"
        "    k = 'probe'\n"
        "    if len(samples['probe']) < 8: samples['probe'].append((rel, sz))\n"
        "  elif name == 'clock.json': k = 'clock'\n"
        "  elif name == 'manifest.json':\n"
        "    k = 'manifest'\n"
        "    if len(samples['manifest']) < 4: samples['manifest'].append((rel, sz))\n"
        "  elif name.startswith('batch0-rank') and name.endswith('.json'): k = 'batch0'\n"
        "  else:\n"
        "    k = 'other'\n"
        "    if len(samples['other']) < 10: samples['other'].append((rel, sz))\n"
        "  cats[k][0] += 1; cats[k][1] += sz\n"
        "print('BOBS'); print(json.dumps({'used_fast': used_fast, 'top_count': len(top), 'top_sample': top[:16], 'total_files': sum(v[0] for v in cats.values()), 'total_bytes': total_bytes, 'ranks_count': len(ranks), 'ranks_minmax': [min(ranks), max(ranks)] if ranks else [], 'cats': cats, 'samples': samples})); print('EOBS')\n"
    )
    try:
        rl = subprocess.run([py_ok, "-B", "-c", list_code, obs_uri], capture_output=True, text=True, timeout=60)
        so = (rl.stdout or "").replace("\r", "")
        if "BOBS\n" in so and "EOBS" in so:
            out["obs"] = json.loads(so.split("BOBS\n", 1)[1].split("EOBS", 1)[0].strip())
        else:
            out["obs_err"] = {"rc": rl.returncode, "err": (rl.stderr or "")[-300:], "tail": so[-250:]}
    except subprocess.TimeoutExpired:
        out["obs_err"] = {"err": "list_timeout_60s"}
elif out["obsutil"]:
    try:
        r = subprocess.run([out["obsutil"], "ls", obs_uri, "-limit=20"], capture_output=True, text=True, timeout=30)
        out["obsutil_ls"] = {"rc": r.returncode, "out": (r.stdout or "")[-800:], "err": (r.stderr or "")[-250:]}
    except Exception as exc:
        out["obsutil_err"] = str(exc)[:150]

print("BP1")
print(json.dumps(out))
print("EP1")
'''


def _clean(text: object, limit: int = 500) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def _win_mem_info():
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]
    ms = MEMORYSTATUSEX()
    ms.dwLength = ctypes.sizeof(ms)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
    return {"total_gb": round(ms.ullTotalPhys / (1024**3), 2), "avail_gb": round(ms.ullAvailPhys / (1024**3), 2), "load_pct": ms.dwMemoryLoad}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        du = shutil.disk_usage("D:/")
        txr_root = Path(args["green_tilexr_root"])
        out_dir = Path(args["green_out_dir"])
        green = {
            "d_total_gb": round(du.total / (1024**3), 1),
            "d_free_gb": round(du.free / (1024**3), 1),
            "ram": _win_mem_info(),
            "py_ver": sys.version.split()[0],
            "out_dir_exists": out_dir.exists(),
            "tilexr_files": {
                rel: (txr_root / rel).is_file()
                for rel in (
                    "src/diagnostics/preload/compact_writer.h",
                    "tools/straggler/hccl_probe_compact.py",
                    "tools/straggler/hccl_probe_analysis.py",
                    "tools/straggler/tilexr-straggler",
                )
            },
        }
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        host = args["entry_host"]
        key_path = args["key_path"]
        obs_uri = args["obs_uri"]
        cands_out = {}
        for c in args["obs_candidates"]:
            cmd = [
                ssh_bin, "-F", "none", "-T", "-i", key_path, "-p", str(int(c["port"])),
                "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=8",
                "-o", "LogLevel=ERROR", f"{c['user']}@{host}", f"python3 -B - '{obs_uri}'",
            ]
            try:
                r = subprocess.run(cmd, input=OBS_PROBE_PY.encode("utf-8"), capture_output=True, timeout=90, creationflags=NO_WIN)
                so = r.stdout.decode("utf-8", "replace").replace("\r", "")
                if "BP1\n" in so and "EP1" in so:
                    info = json.loads(so.split("BP1\n", 1)[1].split("EP1", 1)[0].strip())
                    cands_out[c["name"]] = {"ok": True, **info}
                    if info.get("obs") or info.get("obsutil_ls", {}).get("rc") == 0:
                        break
                else:
                    cands_out[c["name"]] = {"ok": False, "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 220)}
            except subprocess.TimeoutExpired:
                cands_out[c["name"]] = {"ok": False, "err": "ssh_timeout_90s"}
        sys.stdout.write(json.dumps({"green": green, "obs_candidates": cands_out}, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
