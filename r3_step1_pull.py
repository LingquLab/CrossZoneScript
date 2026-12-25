#!/usr/bin/env python3
"""Generic precision OBS-to-local tar pull and MOTD-safe raw SSH byte-stream transfer."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import time
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

STAGE_PY = r'''import concurrent.futures, hashlib, json, os, re, shutil, sys, tarfile, time
from pathlib import Path
import moxing as mox

cfg = json.loads(sys.argv[1])
on_uri = cfg["on_uri"].rstrip("/") + "/"
stage_root = Path(cfg["stage_root"])
tar_path = Path(cfg["stage_tar"])
n_workers = int(cfg.get("n_workers", 32))

if stage_root.exists():
    shutil.rmtree(stage_root)
if tar_path.exists():
    tar_path.unlink()
stage_root.mkdir(parents=True, exist_ok=True)

t0 = time.monotonic()
tasks = []  # (obs_src, local_dst, cat)

# Tiny metadata files from worker0 only (no large train.log / pangu.log)
for name in ("config.json", "summary.json", "steps.jsonl", "status.json"):
    u = f"{on_uri}worker0/{name}"
    try:
        if mox.file.exists(u):
            tasks.append((u, stage_root / "meta" / name, "meta"))
    except Exception:
        pass

def list_worker(w):
    items = []
    cap_u = f"{on_uri}worker{w}/capture/"
    top = sorted(mox.file.list_directory(cap_u, recursive=False))
    for entry in top:
        if entry == "manifest.json":
            items.append((f"{cap_u}{entry}", stage_root / f"worker{w}" / entry, "manifest"))
        elif entry.startswith("batch0-rank") and entry.endswith(".json"):
            items.append((f"{cap_u}{entry}", stage_root / f"worker{w}" / entry, "batch0"))
        elif re.fullmatch(r"rank\d+", entry):
            ru = f"{cap_u}{entry}/"
            for fn in sorted(mox.file.list_directory(ru, recursive=False)):
                if fn.startswith("hccl_probe.") or fn == "clock.json":
                    cat = "probe" if fn.startswith("hccl_probe.") else "clock"
                    items.append((f"{ru}{fn}", stage_root / entry / fn, cat))
    return items

with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    for res in ex.map(list_worker, range(n_workers)):
        tasks.extend(res)

cats = {"probe": [0, 0], "clock": [0, 0], "manifest": [0, 0], "batch0": [0, 0], "meta": [0, 0]}
probe_exts = {}
errs = []

def fetch_one(item):
    src, dst, cat = item
    dst.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(2):
        try:
            mox.file.copy(src, str(dst))
            sz = dst.stat().st_size
            return cat, src, sz, None
        except Exception as exc:
            if attempt == 1:
                return cat, src, 0, f"{type(exc).__name__}:{str(exc)[:100]}"
    return cat, src, 0, "failed"

with concurrent.futures.ThreadPoolExecutor(max_workers=24) as ex:
    for cat, src, sz, err in ex.map(fetch_one, tasks):
        if err:
            errs.append({"src": src[-80:], "err": err})
        else:
            cats[cat][0] += 1
            cats[cat][1] += sz
            if cat == "probe":
                ext = src.rsplit(".", 1)[-1]
                probe_exts[ext] = probe_exts.get(ext, 0) + 1

t_dl = round(time.monotonic() - t0, 2)

# Pack into uncompressed tar and compute SHA-256
t1 = time.monotonic()
with tarfile.open(tar_path, "w") as tf:
    tf.add(stage_root, arcname=".")
tar_size = tar_path.stat().st_size
h = hashlib.sha256()
with tar_path.open("rb") as f:
    for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
        h.update(chunk)
tar_sha = h.hexdigest()
t_pack = round(time.monotonic() - t1, 2)

ranks_seen = sorted(int(p.name[4:]) for p in stage_root.iterdir() if p.is_dir() and re.fullmatch(r"rank\d+", p.name))

print("BSTAGE")
print(json.dumps({
    "ok": len(errs) == 0,
    "task_count": len(tasks),
    "err_count": len(errs),
    "errs_sample": errs[:6],
    "cats": cats,
    "probe_exts": probe_exts,
    "ranks_count": len(ranks_seen),
    "ranks_minmax": [ranks_seen[0], ranks_seen[-1]] if ranks_seen else [],
    "tar_size": tar_size,
    "tar_sha256": tar_sha,
    "dl_s": t_dl,
    "pack_s": t_pack,
}))
print("ESTAGE")
'''


def _clean(text: object, limit: int = 500) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def _ssh_base(ssh_bin, key_path, host, port, user):
    return [
        ssh_bin, "-F", "none", "-T", "-i", key_path, "-p", str(int(port)),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=20",
        "-o", "LogLevel=ERROR", f"{user}@{host}",
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        base = _ssh_base(ssh_bin, args["key_path"], args["entry_host"], args["entry_port"], args["entry_user"])
        mox_py = args["mox_py"]
        cfg = args["stage_cfg"]
        cfg_json = json.dumps(cfg, ensure_ascii=True)

        # 1. Stage OBS capture artifacts on remote CPU notebook into one .tar
        r = subprocess.run(base + [f"{mox_py} -B - '{cfg_json}'"], input=STAGE_PY.encode("utf-8"), capture_output=True, timeout=480, creationflags=NO_WIN)
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BSTAGE\n" not in so or "ESTAGE" not in so:
            sys.stdout.write(json.dumps({"aborted": "stage_failed", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
            return 0
        stage_info = json.loads(so.split("BSTAGE\n", 1)[1].split("ESTAGE", 1)[0].strip())
        tar_size = int(stage_info["tar_size"])
        tar_sha = stage_info["tar_sha256"]
        remote_tar = cfg["stage_tar"]
        remote_root = cfg["stage_root"]

        # 2. Stream raw tar bytes straight to green disk (MOTD-safe sentinel + exact byte count)
        green_out = Path(args["green_out_dir"])
        if green_out.exists():
            shutil.rmtree(green_out)
        green_out.mkdir(parents=True, exist_ok=True)
        local_tar = green_out.parent / f"{green_out.name}.tar"
        if local_tar.exists():
            local_tar.unlink()

        t_x0 = time.monotonic()
        sentinel = b"__TXR_TAR_BEGIN__\n"
        stream_cmd = f"printf '__TXR_TAR_BEGIN__\\n' && cat '{remote_tar}'"
        proc = subprocess.Popen(base + [stream_cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WIN)
        buf = bytearray()
        found = False
        while not found:
            chunk = proc.stdout.read(4096)
            if not chunk:
                break
            buf.extend(chunk)
            idx = buf.find(sentinel)
            if idx >= 0:
                found = True
                leftover = bytes(buf[idx + len(sentinel):])
                break
            if len(buf) > 1024 * 1024:
                break
        if not found:
            proc.kill()
            sys.stdout.write(json.dumps({"aborted": "sentinel_not_found", "stage": stage_info}) + "\n")
            return 0

        h = hashlib.sha256()
        written = 0
        with local_tar.open("wb") as f:
            if leftover:
                take = leftover[:tar_size]
                f.write(take)
                h.update(take)
                written += len(take)
            while written < tar_size:
                need = min(1024 * 1024, tar_size - written)
                chunk = proc.stdout.read(need)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                written += len(chunk)
        proc.wait(timeout=30)
        t_xfer = round(time.monotonic() - t_x0, 2)
        local_sha = h.hexdigest()
        sha_ok = (written == tar_size) and (local_sha == tar_sha)
        if not sha_ok:
            sys.stdout.write(json.dumps({"aborted": "sha_mismatch", "written": written, "expected": tar_size, "local_sha": local_sha, "remote_sha": tar_sha, "stage": stage_info}) + "\n")
            return 0

        # 3. Extract locally on green D: and verify file count
        with tarfile.open(local_tar, "r") as tf:
            tf.extractall(path=green_out)
        local_tar.unlink()
        ext_files = sum(1 for p in green_out.rglob("*") if p.is_file())
        ext_bytes = sum(p.stat().st_size for p in green_out.rglob("*") if p.is_file())
        rank_dirs = sorted(int(p.name[4:]) for p in green_out.iterdir() if p.is_dir() and re.fullmatch(r"rank\d+", p.name))

        # 4. Clean remote staging dir & tar on remote host
        cl = subprocess.run(base + [f"rm -rf '{remote_root}' '{remote_tar}' && echo CLEAN_OK"], capture_output=True, text=True, timeout=60, creationflags=NO_WIN)
        remote_cleaned = "CLEAN_OK" in (cl.stdout or "")

        sys.stdout.write(json.dumps({
            "stage": stage_info,
            "xfer_s": t_xfer,
            "sha_match": sha_ok,
            "extracted_files": ext_files,
            "extracted_bytes": ext_bytes,
            "extracted_ranks": len(rank_dirs),
            "remote_cleaned": remote_cleaned,
            "green_out_dir": str(green_out),
        }, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
