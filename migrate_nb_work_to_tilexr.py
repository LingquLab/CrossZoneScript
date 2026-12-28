#!/usr/bin/env python3
"""Atomic same-FS migration of approved Notebook work items into target subtree, manifest, deps copy, and multi-node verify."""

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

MIGRATE_PY = r'''import base64, datetime, json, os, shlex, stat, subprocess, sys
from pathlib import Path

cfg = json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
work_root = Path(cfg["work_root"])
target_root = Path(cfg["target_root"])
items = cfg["items"]
untouched = cfg["untouched"]
preserve_subs = cfg["preserve_subs"]
expected_uid = int(cfg["expected_uid"])
manifest_name = cfg["manifest_name"]

def run_cmd(cmd, timeout=30):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()

def du_sh(p: Path):
    rc, so, _ = run_cmd(["du", "-sh", str(p)], timeout=30)
    return so.split("\t")[0].strip() if rc == 0 and so else f"ERR:{rc}"

def mtime_iso(st):
    return datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")

def snap_stat(p: Path):
    if not p.exists() and not p.is_symlink():
        return {"exists": False}
    st = os.lstat(p)
    return {"exists": True, "uid": st.st_uid, "ino": st.st_ino, "mtime": mtime_iso(st), "is_symlink": stat.S_ISLNK(st.st_mode)}

def check_symlinks(root_p: Path, max_depth=4):
    total = 0
    broken = []
    abs_n = 0
    if not root_p.is_dir():
        return {"total": 0, "abs": 0, "broken_count": 0, "broken": []}
    for cur, dirs, files in os.walk(root_p, followlinks=False):
        rel = os.path.relpath(cur, root_p)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        if depth > max_depth:
            dirs[:] = []
            continue
        kept = []
        for d in sorted(dirs):
            dp = Path(cur) / d
            if dp.is_symlink():
                total += 1
                tgt = os.readlink(dp)
                if os.path.isabs(tgt): abs_n += 1
                if not dp.exists(): broken.append(f"{os.path.relpath(dp, root_p)} -> {tgt}")
            else:
                kept.append(d)
        dirs[:] = kept
        for f in sorted(files):
            fp = Path(cur) / f
            if fp.is_symlink():
                total += 1
                tgt = os.readlink(fp)
                if os.path.isabs(tgt): abs_n += 1
                if not fp.exists(): broken.append(f"{os.path.relpath(fp, root_p)} -> {tgt}")
    return {"total": total, "abs": abs_n, "broken_count": len(broken), "broken": broken[:10]}

# Pre-flight validation (fail closed before any mutation!)
before_count = len(os.listdir(work_root))
untouched_before = {name: snap_stat(work_root / name) for name in untouched}
preserve_before = {rel: snap_stat(Path(rel)) for rel in preserve_subs}

plan = []
archive_dir = target_root / "archive"
for name in items:
    src = work_root / name
    dst = archive_dir / name
    if not src.exists() or src.is_symlink():
        print("BMIG"); print(json.dumps({"aborted": "src_invalid", "item": name})); print("EMIG"); sys.exit(0)
    st = os.lstat(src)
    if st.st_uid != expected_uid:
        print("BMIG"); print(json.dumps({"aborted": "uid_mismatch", "item": name, "uid": st.st_uid})); print("EMIG"); sys.exit(0)
    if dst.exists() or dst.is_symlink():
        print("BMIG"); print(json.dumps({"aborted": "dst_exists", "item": name})); print("EMIG"); sys.exit(0)
    plan.append({
        "name": name,
        "src": str(src),
        "dst": str(dst),
        "uid": st.st_uid,
        "inode_before": st.st_ino,
        "mtime": mtime_iso(st),
        "size_du": du_sh(src),
    })

# Step 1: mkdir target skeleton
deps_dir = target_root / "deps"
for sub in (deps_dir, deps_dir / "verbs-sdk", target_root / "builds", target_root / "dists", archive_dir):
    sub.mkdir(parents=True, exist_ok=True)

# Step 2: atomic same-FS rename for each approved item
moved = []
for ent in plan:
    os.rename(ent["src"], ent["dst"])
    st_after = os.lstat(ent["dst"])
    ent["inode_after"] = st_after.st_ino
    ent["inode_match"] = (ent["inode_after"] == ent["inode_before"])
    ent["rollback_cmd"] = f"mv {shlex.quote(ent['dst'])} {shlex.quote(ent['src'])}"
    moved.append(ent)

# Step 3: write rollback manifest
manifest_path = archive_dir / manifest_name
manifest_obj = {
    "date": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    "host": os.uname().nodename,
    "work_root": str(work_root),
    "target_root": str(target_root),
    "item_count": len(moved),
    "all_inode_match": all(x["inode_match"] for x in moved),
    "items": moved,
    "rollback_all": " && ".join(x["rollback_cmd"] for x in reversed(moved)),
}
manifest_path.write_text(json.dumps(manifest_obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

# Step 4: independent cp -a of driver-build-view into deps/
drv_src = archive_dir / cfg["drv_src_rel"]
drv_dst = deps_dir / "driver-build-view"
drv_info = {"src_exists": drv_src.is_dir(), "dst_preexists": drv_dst.exists()}
if drv_src.is_dir() and not drv_dst.exists():
    drv_info["src_du"] = du_sh(drv_src)
    drv_info["src_symlinks"] = check_symlinks(drv_src)
    rc_cp, _, err_cp = run_cmd(["cp", "-a", str(drv_src), str(drv_dst)], timeout=60)
    drv_info["cp_rc"] = rc_cp
    drv_info["cp_err"] = err_cp[:160]
    drv_info["dst_du"] = du_sh(drv_dst)
    drv_info["dst_symlinks"] = check_symlinks(drv_dst)
elif drv_dst.exists():
    drv_info["dst_du"] = du_sh(drv_dst)
    drv_info["dst_symlinks"] = check_symlinks(drv_dst)

ibv_hdr = drv_dst / "include/ibv_extend.h"
drv_info["ibv_extend_exists"] = ibv_hdr.is_file()
if ibv_hdr.is_file():
    raw_head = ibv_hdr.read_bytes()[:64]
    drv_info["ibv_extend_readable"] = len(raw_head) > 0
    drv_info["ibv_extend_size"] = ibv_hdr.stat().st_size

# Step 5: post-migration verification on primary node
after_count = len(os.listdir(work_root))
src_still_present = [n for n in items if (work_root / n).exists() or (work_root / n).is_symlink()]
untouched_after = {name: snap_stat(work_root / name) for name in untouched}
preserve_after = {rel: snap_stat(Path(rel)) for rel in preserve_subs}
untouched_ok = (untouched_before == untouched_after)
preserve_ok = (preserve_before == preserve_after)
archive_symlinks = {ent["name"]: check_symlinks(Path(ent["dst"])) for ent in moved if Path(ent["dst"]).is_dir()}

out = {
    "host": os.uname().nodename,
    "before_count": before_count,
    "after_count": after_count,
    "count_delta": after_count - before_count,
    "src_still_present": src_still_present,
    "all_inode_match": manifest_obj["all_inode_match"],
    "moved": moved,
    "manifest_path": str(manifest_path),
    "manifest_exists": manifest_path.is_file(),
    "driver_build_view": drv_info,
    "archive_symlinks": archive_symlinks,
    "untouched_ok": untouched_ok,
    "untouched_before": untouched_before,
    "untouched_after": untouched_after,
    "preserve_ok": preserve_ok,
    "skeleton_dirs": sorted(os.listdir(target_root)),
    "deps_dirs": sorted(os.listdir(deps_dir)),
}
print("BMIG")
print(json.dumps(out))
print("EMIG")
'''

PEER_VERIFY_PY = r'''import base64, json, os, sys
from pathlib import Path

cfg = json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
work_root = Path(cfg["work_root"])
target_root = Path(cfg["target_root"])
archive_dir = target_root / "archive"
items = cfg["items"]
ibv_hdr = target_root / "deps/driver-build-view/include/ibv_extend.h"

inodes = {}
for n in items:
    p = archive_dir / n
    inodes[n] = os.lstat(p).st_ino if p.exists() else None
print("BPV")
print(json.dumps({
    "host": os.uname().nodename,
    "work_count": len(os.listdir(work_root)),
    "old_present": [n for n in items if (work_root / n).exists() or (work_root / n).is_symlink()],
    "archive_inodes": inodes,
    "manifest_exists": (archive_dir / cfg["manifest_name"]).is_file(),
    "ibv_extend_exists": ibv_hdr.is_file(),
    "ibv_extend_readable": (len(ibv_hdr.read_bytes()[:32]) > 0) if ibv_hdr.is_file() else False,
    "deps_dirs": sorted(os.listdir(target_root / "deps")) if (target_root / "deps").is_dir() else [],
    "skeleton_dirs": sorted(os.listdir(target_root)) if target_root.is_dir() else [],
}))
print("EPV")
'''


def _clean(t: object, lim: int = 240) -> str:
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
    cfg_b64 = base64.b64encode(json.dumps(args["mig_cfg"]).encode("utf-8")).decode("ascii")
    prim = args["primary"]
    r = subprocess.run(
        [ssh_bin, *opts, "-p", str(int(prim["port"])), f"{prim['user']}@{host}", f"python3 -B - {cfg_b64}"],
        input=MIGRATE_PY.encode("utf-8"), capture_output=True, timeout=180, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BMIG\n" not in so or "EMIG" not in so:
        sys.stdout.write(json.dumps({"aborted": "primary_parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"))}) + "\n")
        return 0
    mig_out = json.loads(so.split("BMIG\n", 1)[1].split("EMIG", 1)[0].strip())

    def chk_peer(item):
        name, port, user = item["name"], int(item["port"]), item["user"]
        try:
            with socket.create_connection((host, port), timeout=3.0):
                pass
            pr = subprocess.run(
                [ssh_bin, *opts, "-p", str(port), f"{user}@{host}", f"python3 -B - {cfg_b64}"],
                input=PEER_VERIFY_PY.encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN,
            )
            pso = pr.stdout.decode("utf-8", "replace").replace("\r", "")
            if "BPV\n" in pso and "EPV" in pso:
                return name, json.loads(pso.split("BPV\n", 1)[1].split("EPV", 1)[0].strip())
            return name, {"rc": pr.returncode, "err": _clean(pr.stderr.decode("utf-8", "replace"))}
        except Exception as exc:
            return name, {"err": type(exc).__name__}

    peers = {}
    if args.get("verify_peers") and "aborted" not in mig_out:
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(args["verify_peers"])) as ex:
            peers = dict(ex.map(chk_peer, args["verify_peers"]))

    sys.stdout.write(json.dumps({"primary": mig_out, "peers": peers}, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
