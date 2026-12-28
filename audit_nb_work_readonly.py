#!/usr/bin/env python3
"""Strictly read-only audit of Notebook /home/ma-user/work storage, owned artifacts, symlinks, refs, and processes."""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NB_AUDIT_PY = r'''import base64, datetime, json, os, re, shutil, stat, subprocess, sys
from pathlib import Path

cfg = json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
work_root = Path(cfg["work_root"])
home_root = Path(cfg["home_root"])
target_dir = Path(cfg["target_dir"])
match_kws = [k.lower() for k in cfg["match_kws"]]
tmp_kws = [k.lower() for k in cfg["tmp_kws"]]
ref_tokens = [k.lower() for k in cfg["ref_tokens"]]
skip_du_names = set(cfg.get("skip_du_names", []))

def run_cmd(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as exc:
        return -1, "", type(exc).__name__

def du_sh(p: Path):
    if p.name in skip_du_names:
        return "SKIP"
    rc, so, _ = run_cmd(["du", "-sh", str(p)], timeout=20)
    return so.split("\t")[0].strip() if rc == 0 and so else f"ERR:{rc}"

def mtime_iso(st):
    return datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")

def ftype(st):
    if stat.S_ISLNK(st.st_mode):
        return "symlink"
    if stat.S_ISDIR(st.st_mode):
        return "dir"
    if stat.S_ISREG(st.st_mode):
        return "file"
    return "other"

def redact(s):
    s = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<IP>", str(s))
    return s[:180]

# 1. Mount & dev/inode check
_, df_out, _ = run_cmd(["df", "-Th", str(work_root)], timeout=10)
st_work = os.lstat(work_root) if work_root.exists() else None
mount_info = {
    "host": os.uname().nodename,
    "df": [redact(l) for l in df_out.splitlines()[-1:]],
    "dev": st_work.st_dev if st_work else None,
    "ino": st_work.st_ino if st_work else None,
    "uid": st_work.st_uid if st_work else None,
}
# Also inspect target_dir dev/ino if exists
if target_dir.exists():
    stt = os.lstat(target_dir)
    mount_info["target_exists"] = True
    mount_info["target_dev_ino"] = f"{stt.st_dev}:{stt.st_ino}"
    mount_info["target_mtime"] = mtime_iso(stt)
else:
    mount_info["target_exists"] = False

run_deep = bool(cfg.get("run_deep", True))
out = {"mount": mount_info}
if not run_deep:
    # Quick identity check of top-level entries count for volume comparison
    names = sorted(os.listdir(work_root)) if work_root.is_dir() else []
    out["work_count"] = len(names)
    out["work_sample"] = names[:10] + names[-5:]
    # Per-container checks (tmp, home, rc_refs, py_envs, ps) run on EVERY notebook
    _, ps_out, _ = run_cmd(["ps", "-eo", "pid,user,etime,args", "--no-headers"], timeout=10)
    ps_hits = []
    for ln in ps_out.splitlines():
        ll = ln.lower()
        if any(tok in ll for tok in ref_tokens) and "python3 -b -" not in ll:
            ps_hits.append(redact(ln.strip()))
    out["ps_hits"] = ps_hits[:20]
    out["target_children"] = sorted(os.listdir(target_dir))[:30] if target_dir.is_dir() else []
    tmp_hits = []
    try:
        all_tmp = sorted(os.listdir("/tmp"))
        out["tmp_total"] = len(all_tmp)
        for name in all_tmp:
            if any(k in name.lower() for k in tmp_kws):
                p = Path("/tmp") / name
                try:
                    st = os.lstat(p)
                    tmp_hits.append({"name": name, "type": ftype(st), "mtime": mtime_iso(st), "uid": st.st_uid})
                except OSError:
                    pass
    except OSError:
        out["tmp_total"] = -1
    out["tmp_hits"] = tmp_hits[:30]
    out["tmp_hits_total"] = len(tmp_hits)
    out["home_hits"] = [{"name": n, "type": ftype(os.lstat(home_root / n))} for n in sorted(os.listdir(home_root)) if any(k in n.lower() for k in tmp_kws)]
    rc_refs = {}
    for fn in (".bashrc", ".profile", ".bash_profile", ".env"):
        fp = home_root / fn
        if fp.is_file():
            hits = [f"L{idx}:{redact(ln.strip())}" for idx, ln in enumerate(fp.read_text(encoding="utf-8", errors="replace").splitlines(), 1)
                    if any(tok in ln.lower() for tok in ref_tokens) and not any(sec in ln.lower() for sec in ("secret", "password", "token", "ak=", "sk="))]
            rc_refs[fn] = hits[:12]
    out["rc_refs"] = rc_refs
    py_envs = {}
    for label, py_exe in (("default_py3", shutil.which("python3") or "python3"), ("pytorch_210", "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11")):
        if not (py_exe == "python3" or Path(py_exe).is_file()):
            py_envs[label] = {"exists": False}; continue
        snip = "import importlib.metadata as md,json\nd={'ver':None,'file':None,'direct_url':None}\ntry:\n dist=md.distribution('tilexr-straggler');d['ver']=dist.version;du=dist.read_text('direct_url.json');d['direct_url']=du[:200] if du else None\nexcept Exception: pass\ntry:\n import tilexr_straggler as t;d['file']=t.__file__\nexcept Exception: pass\nprint(json.dumps(d))\n"
        rc, so, _ = run_cmd([py_exe, "-B", "-c", snip], timeout=20)
        py_envs[label] = json.loads(so.splitlines()[-1]) if rc == 0 and so and so.splitlines()[-1].startswith("{") else {"rc": rc}
    out["py_envs"] = py_envs
    print("BNBA")
    print(json.dumps(out))
    print("ENBA")
    sys.exit(0)

# 2. Scan /home/ma-user/work top-level entries matching our keywords
candidates = []
other_count = 0
for name in sorted(os.listdir(work_root)):
    nl = name.lower()
    p = work_root / name
    if any(k in nl for k in match_kws):
        st = os.lstat(p)
        ent = {
            "name": name,
            "type": ftype(st),
            "size": du_sh(p) if st.st_mode and not stat.S_ISLNK(st.st_mode) else f"{st.st_size}B",
            "mtime": mtime_iso(st),
            "uid": st.st_uid,
            "ino": st.st_ino,
            "symlink_to": os.readlink(p) if stat.S_ISLNK(st.st_mode) else None,
        }
        candidates.append(ent)
    else:
        other_count += 1
out["work_other_count"] = other_count
out["work_candidates"] = candidates

# Check if there is a nested structure inside target_dir (depth 2)
tgt_tree = []
if target_dir.is_dir():
    for name in sorted(os.listdir(target_dir))[:40]:
        p = target_dir / name
        st = os.lstat(p)
        subs = []
        if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode):
            subs = sorted(os.listdir(p))[:25]
        tgt_tree.append({"name": name, "type": ftype(st), "size": du_sh(p) if not stat.S_ISLNK(st.st_mode) else f"{st.st_size}B", "mtime": mtime_iso(st), "subs": subs})
out["target_tree"] = tgt_tree
out["target_size"] = du_sh(target_dir) if target_dir.is_dir() else "NONE"

# Check /home/ma-user top-level matching entries
home_hits = []
for name in sorted(os.listdir(home_root)):
    if any(k in name.lower() for k in tmp_kws):
        p = home_root / name
        st = os.lstat(p)
        home_hits.append({"name": name, "type": ftype(st), "size": du_sh(p), "mtime": mtime_iso(st)})
out["home_hits"] = home_hits

# Check /tmp matching entries (non-recursive listdir only!)
tmp_hits = []
try:
    all_tmp = sorted(os.listdir("/tmp"))
    out["tmp_total"] = len(all_tmp)
    for name in all_tmp:
        nl = name.lower()
        if any(k in nl for k in tmp_kws):
            p = Path("/tmp") / name
            try:
                st = os.lstat(p)
                tmp_hits.append({"name": name, "type": ftype(st), "mtime": mtime_iso(st), "uid": st.st_uid})
            except OSError:
                pass
except OSError:
    out["tmp_total"] = -1
out["tmp_hits"] = tmp_hits[:40]
out["tmp_hits_total"] = len(tmp_hits)

# 3a. Walk our owned candidate dirs (bounded depth=4, skip big non-owned dirs like shared tilexr if huge)
owned_names = [c["name"] for c in candidates if c["type"] == "dir" and c["name"] in cfg.get("inspect_dirs", [])]
if not owned_names:
    owned_names = [c["name"] for c in candidates if c["type"] == "dir" and c["name"] != target_dir.name and any(t in c["name"].lower() for t in cfg.get("owned_prefixes", []))]

symlinks = {}
cmake_refs = {}
for name in owned_names:
    root_p = work_root / name
    slist = []
    clist = []
    visited = 0
    for cur, dirs, files in os.walk(root_p, followlinks=False):
        rel = os.path.relpath(cur, root_p)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        if depth > 4:
            dirs[:] = []
            continue
        visited += 1
        if visited > 1500:
            slist.append({"truncated": True})
            break
        # Check dir symlinks too (do not descend into symlinked dirs)
        kept_dirs = []
        for d in sorted(dirs):
            dp = Path(cur) / d
            if dp.is_symlink():
                tgt = os.readlink(dp)
                slist.append({"rel": os.path.relpath(dp, root_p), "to": tgt, "abs": os.path.isabs(tgt), "exists": dp.exists()})
            else:
                kept_dirs.append(d)
        dirs[:] = kept_dirs
        for f in sorted(files):
            fp = Path(cur) / f
            if fp.is_symlink():
                tgt = os.readlink(fp)
                slist.append({"rel": os.path.relpath(fp, root_p), "to": tgt, "abs": os.path.isabs(tgt), "exists": fp.exists()})
            elif f == "CMakeCache.txt":
                try:
                    lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
                    hits = [l.strip()[:160] for l in lines if any(x in l for x in ("/home/ma-user/work", "/tmp/tilexr", "ASCEND_DRIVER_PATH:", "CMAKE_INSTALL_PREFIX:", "CMAKE_HOME_DIRECTORY:", "TILEXR_IBV_EXTEND_INCLUDE:", "CMAKE_CXX_FLAGS:", "TILEXR_HAVE_IBVERBS"))]
                    clist.append({"rel": os.path.relpath(fp, root_p), "n_hits": len(hits), "hits": hits[:12]})
                except OSError:
                    pass
    symlinks[name] = {"count": len(slist), "abs_count": sum(1 for x in slist if x.get("abs")), "broken_count": sum(1 for x in slist if x.get("exists") is False), "sample": slist[:20]}
    if clist:
        cmake_refs[name] = clist
out["symlinks"] = symlinks
out["cmake_refs"] = cmake_refs

# 3b. Shell rc files, python envs, and running processes
rc_refs = {}
for fn in (".bashrc", ".profile", ".bash_profile", ".env"):
    fp = home_root / fn
    if fp.is_file():
        hits = []
        for idx, ln in enumerate(fp.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            ll = ln.lower()
            if any(tok in ll for tok in ref_tokens) and not any(sec in ll for sec in ("secret", "password", "token", "ak=", "sk=")):
                hits.append(f"L{idx}:{redact(ln.strip())}")
        rc_refs[fn] = hits[:12]
out["rc_refs"] = rc_refs

py_envs = {}
for label, py_exe in (
    ("default_py3", shutil.which("python3") or "python3"),
    ("pytorch_210", "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11"),
):
    if not (py_exe == "python3" or Path(py_exe).is_file()):
        py_envs[label] = {"exists": False}
        continue
    snip = (
        "import importlib.metadata as md, json\n"
        "d = {'ver': None, 'file': None, 'direct_url': None}\n"
        "try:\n"
        "  dist = md.distribution('tilexr-straggler')\n"
        "  d['ver'] = dist.version\n"
        "  du = dist.read_text('direct_url.json')\n"
        "  d['direct_url'] = du[:200] if du else None\n"
        "except Exception: pass\n"
        "try:\n"
        "  import tilexr_straggler as t; d['file'] = t.__file__\n"
        "except Exception: pass\n"
        "print(json.dumps(d))\n"
    )
    rc, so, _ = run_cmd([py_exe, "-B", "-c", snip], timeout=20)
    py_envs[label] = json.loads(so.splitlines()[-1]) if rc == 0 and so and so.splitlines()[-1].startswith("{") else {"rc": rc}
out["py_envs"] = py_envs

_, ps_out, _ = run_cmd(["ps", "-eo", "pid,user,etime,args", "--no-headers"], timeout=10)
ps_hits = []
for ln in ps_out.splitlines():
    ll = ln.lower()
    if any(tok in ll for tok in ref_tokens) and "python3 -b -" not in ll:
        ps_hits.append(redact(ln.strip()))
out["ps_hits"] = ps_hits[:20]

print("BNBA")
print(json.dumps(out))
print("ENBA")
'''


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    host = args["entry_host"]
    opts = [
        "-F", "none", "-T", "-i", args["key_path"],
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10",
        "-o", "LogLevel=ERROR",
    ]

    def probe_one(item):
        name = item["name"]
        port = int(item["port"])
        user = item["user"]
        cfg = dict(args["audit_cfg"])
        cfg["run_deep"] = bool(item.get("deep", False))
        cfg_b64 = base64.b64encode(json.dumps(cfg).encode("utf-8")).decode("ascii")
        try:
            with socket.create_connection((host, port), timeout=3.0):
                pass
            r = subprocess.run(
                [ssh_bin, *opts, "-p", str(port), f"{user}@{host}", f"python3 -B - {cfg_b64}"],
                input=NB_AUDIT_PY.encode("utf-8"), capture_output=True, timeout=180, creationflags=NO_WIN,
            )
            so = r.stdout.decode("utf-8", "replace").replace("\r", "")
            if "BNBA\n" in so and "ENBA" in so:
                return name, json.loads(so.split("BNBA\n", 1)[1].split("ENBA", 1)[0].strip())
            return name, {"rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 220)}
        except Exception as exc:
            return name, {"reachable": False, "err": type(exc).__name__}

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(args["notebooks"])) as ex:
        res = dict(ex.map(probe_one, args["notebooks"]))
    sys.stdout.write(json.dumps(res, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
