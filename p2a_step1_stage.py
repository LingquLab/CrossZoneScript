#!/usr/bin/env python3
"""Generic silent script: fetch branch on green, git archive, scp to remote, inspect build env."""

from __future__ import annotations

import argparse
import hashlib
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


def _clean(text: object, limit: int = 800) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for ch in iter(lambda: f.read(1 << 20), b""):
            h.update(ch)
    return h.hexdigest()


REMOTE_INSPECT_PY = """import json, os, shutil, subprocess, sys, tarfile
from pathlib import Path
ws = Path(sys.argv[1])
tgz = Path(sys.argv[2])
src = ws / "src"
if not (src / "CMakeLists.txt").is_file():
    if src.exists():
        shutil.rmtree(src)
    src.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tgz, "r:gz") as tf:
        tf.extractall(src)
def which(n): return shutil.which(n) or ""
def run(cmd, t=10):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t)
        return r.returncode, (r.stdout or "").strip()
    except Exception as ex:
        return -1, str(ex)
_, cmake_v = run(["cmake", "--version"])
_, gxx_v = run(["g++", "--version"])
_, rdma_hdr = run(["bash", "-c", "ls -la /usr/include/infiniband/verbs.h /usr/local/Ascend/cann-9.2.2/include/ 2>&1 | head -n 10"])
_, shared_ls = run(["bash", "-c", "find /mnt/sfsturbo/tilexr/shared /tmp -maxdepth 3 \\\\( -iname '*spdlog*' -o -iname '*picojson*' -o -iname '*wheel026*' \\\\) 2>/dev/null | head -n 20"])
# Check scripts/build_straggler_wheel.py & CMakeLists.txt options
bsw = (src / "scripts/build_straggler_wheel.py").read_text(encoding="utf-8", errors="replace")[:2600] if (src / "scripts/build_straggler_wheel.py").is_file() else ""
cm = (src / "CMakeLists.txt").read_text(encoding="utf-8", errors="replace")
cm_opts = [l.strip()[:140] for l in cm.splitlines() if any(k in l for k in ("option(", "STRAGGLER", "DIAGNOSTICS", "SPDLOG", "PICOJSON", "RDMA", "FMT", "find_package", "CMAKE_BUILD_TYPE"))][:35]
# Check if lib/tests exist
t_files = sorted(str(p.relative_to(src)) for p in (src / "tests/diagnostics/integration").glob("*.py")) if (src / "tests/diagnostics/integration").is_dir() else []
_, nproc = run(["nproc"])
_, disk = run(["df", "-h", str(ws)])
_, smi = run(["npu-smi", "info"])
idle = sum(1 for l in smi.splitlines() if "No running processes found in NPU" in l)
print("BS1")
print(json.dumps({
    "extracted": True,
    "cmake": cmake_v.splitlines()[0] if cmake_v else "",
    "gxx": gxx_v.splitlines()[0] if gxx_v else "",
    "ninja": which("ninja"),
    "make": which("make"),
    "patchelf": which("patchelf"),
    "readelf": which("readelf"),
    "nm": which("nm"),
    "nproc": nproc,
    "w0_idle": idle,
    "disk": disk.splitlines()[-1] if disk else "",
    "rdma_hdr": rdma_hdr[:300],
    "shared_hits": shared_ls.splitlines()[:15],
    "cm_opts": cm_opts,
    "bsw_head": bsw[:1800],
    "test_files": t_files,
}))
print("ES1")
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        repo = Path(args["green_repo"])
        branch = args["branch"]
        expected_sha = args["expected_sha"]
        out_dir = Path(args["green_out_dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        res = {}

        # 1. git fetch & verify FETCH_HEAD == expected_sha
        gf = subprocess.run(
            ["git", "-C", str(repo), "fetch", "origin", branch],
            capture_output=True, text=True, timeout=90, creationflags=NO_WIN,
        )
        res["git_fetch_rc"] = gf.returncode
        if gf.returncode != 0:
            res["git_fetch_err"] = _clean(gf.stderr, 400)
            sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
            return 0
        fh = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "FETCH_HEAD"],
            capture_output=True, text=True, timeout=15, creationflags=NO_WIN,
        )
        actual_sha = (fh.stdout or "").strip()
        res["fetch_head"] = actual_sha
        if actual_sha != expected_sha:
            res["aborted"] = "sha_mismatch"
            sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
            return 0

        # Check green build/wheel026 dir just for reference build flags if any log exists
        prev_dir = Path(args.get("prev_build_dir", "")) if args.get("prev_build_dir") else None
        if prev_dir and prev_dir.is_dir():
            res["prev_build_files"] = sorted(p.name for p in prev_dir.iterdir())[:20]

        # 2. Clean git archive tarball
        tgz_path = out_dir / "tilexr-src.tar.gz"
        ga = subprocess.run(
            ["git", "-C", str(repo), "archive", "--format=tar.gz", "-o", str(tgz_path), expected_sha],
            capture_output=True, text=True, timeout=120, creationflags=NO_WIN,
        )
        if ga.returncode != 0 or not tgz_path.is_file():
            res["aborted"] = "git_archive_failed"
            res["err"] = _clean(ga.stderr, 300)
            sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
            return 0
        tgz_sha = _sha256(tgz_path)
        res["archive"] = {"path": str(tgz_path), "size": tgz_path.stat().st_size, "sha256": tgz_sha}

        # 3. Direct scp.EXE to remote isolated workspace
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        scp_bin = args.get("scp_bin") or shutil.which("scp") or "scp"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        if not Path(scp_bin).is_file():
            scp_bin = shutil.which("scp") or scp_bin
        opts = [
            "-F", "none", "-i", args["key_path"],
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR",
        ]
        ws = args["remote_ws"]
        mk = subprocess.run(
            [ssh_bin, "-T"] + opts + ["-p", str(int(args["entry_port"])), f"root@{args['entry_host']}", f"mkdir -p {shlex.quote(ws)}"],
            capture_output=True, timeout=30, creationflags=NO_WIN,
        )
        if mk.returncode != 0:
            res["aborted"] = "remote_unreachable"
            res["ssh_rc"] = mk.returncode
            res["ssh_err"] = _clean(mk.stderr.decode("utf-8", "replace"), 300)
            sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
            return 0
        remote_tgz = f"{ws}/tilexr-src.tar.gz"
        sc = subprocess.run(
            [scp_bin, "-q"] + opts + ["-P", str(int(args["entry_port"])), str(tgz_path), f"root@{args['entry_host']}:{remote_tgz}"],
            capture_output=True, timeout=180, creationflags=NO_WIN,
        )
        if sc.returncode != 0:
            res["aborted"] = "scp_failed"
            res["scp_rc"] = sc.returncode
            res["scp_err"] = _clean(sc.stderr.decode("utf-8", "replace"), 300)
            sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
            return 0

        # Verify remote sha256 + extract + inspect build environment
        ri = subprocess.run(
            [ssh_bin, "-T"] + opts + ["-p", str(int(args["entry_port"])), f"root@{args['entry_host']}", f"sha256sum {shlex.quote(remote_tgz)}; python3 -B - {shlex.quote(ws)} {shlex.quote(remote_tgz)}"],
            input=REMOTE_INSPECT_PY.encode("utf-8"), capture_output=True, timeout=90, creationflags=NO_WIN,
        )
        so = ri.stdout.decode("utf-8", "replace").replace("\r", "")
        rsha_match = re.search(r"\b([0-9a-f]{64})\b", so)
        res["remote_sha256"] = rsha_match.group(1) if rsha_match else ""
        res["sha_match"] = (res["remote_sha256"] == tgz_sha)
        if "BS1\n" in so and "ES1" in so:
            res["remote"] = json.loads(so.split("BS1\n", 1)[1].split("ES1", 1)[0].strip())
        else:
            res["remote_err"] = {"rc": ri.returncode, "err": _clean(ri.stderr.decode("utf-8", "replace"), 300)}
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
