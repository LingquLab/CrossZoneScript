#!/usr/bin/env python3
"""Upload, build, and run ascend_a5_mem_microbench on ModelArts worker-0."""

import argparse
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tarfile


def clean(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def find_key() -> str:
    home = pathlib.Path.home()
    for p in (
        home / ".ssh" / "public_huabei3_fp8.pem",
        home / "AppData" / "Local" / "CrossZone" / "credentials" / "public_huabei3_fp8.pem",
    ):
        if p.is_file():
            return str(p)
    raise FileNotFoundError("public_huabei3_fp8.pem not found")


def make_tar_bytes(repo_root: pathlib.Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for rel_dir in ("ascend_a5_mem_microbench", "deep_gemm_inc"):
            base = repo_root / rel_dir
            for p in sorted(base.rglob("*")):
                if p.is_file():
                    arc = p.relative_to(repo_root).as_posix()
                    data = p.read_bytes()
                    # Normalize CRLF -> LF for shell/python/c++ text files
                    if p.suffix in (".sh", ".py", ".hpp", ".cpp", ".asc", ".md"):
                        data = data.replace(b"\r\n", b"\n")
                    ti = tarfile.TarInfo(name=arc)
                    ti.size = len(data)
                    ti.mode = 0o755 if p.suffix in (".sh", ".py") else 0o644
                    tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com")
    parser.add_argument("--port", type=int, default=31215)
    parser.add_argument("--user", default="admin")
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument("--step", default="all")
    parser.add_argument("--trials", type=int, default=15)
    parser.add_argument("--mode", default="build_and_run", choices=("build", "run", "build_and_run"))
    parser.add_argument("--args-file", default=None)
    args, _ = parser.parse_known_args()
    if args.args_file and pathlib.Path(args.args_file).is_file():
        overrides = json.loads(pathlib.Path(args.args_file).read_text(encoding="utf-8"))
        for k, v in overrides.items():
            if hasattr(args, k):
                setattr(args, k, v)

    repo_root = pathlib.Path(__file__).resolve().parent
    key_path = find_key()
    remote_dir = f"/tmp/tilexr/{args.user}/ma-job-e43a18c5-1d37-44e8-a81d-53526a1c0a39/a5_mem_microbench_work"
    nfs_out_dir = f"/mnt/sfsturbo/tilexr/workspaces/{args.user}/runs/a5_mem_microbench"

    ssh_base = [
        "ssh", "-T",
        "-i", key_path,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15",
        "-o", "StrictHostKeyChecking=no",
        "-p", str(args.port),
        f"root@{args.host}",
    ]

    if args.mode in ("build", "build_and_run"):
        tar_bytes = make_tar_bytes(repo_root)
        upload_cmd = ssh_base + [f"mkdir -p '{remote_dir}' && tar -xzf - -C '{remote_dir}' && echo UPLOAD_OK"]
        r = subprocess.run(upload_cmd, input=tar_bytes, capture_output=True, timeout=60)
        so = clean(r.stdout.decode("utf-8", "ignore"))
        se = clean(r.stderr.decode("utf-8", "ignore"))
        if r.returncode != 0 or "UPLOAD_OK" not in so:
            print(f"UPLOAD_FAILED rc={r.returncode}\nSTDERR:\n{se[-1500:]}\nSTDOUT:\n{so[-1000:]}", file=sys.stderr)
            return r.returncode or 1

    remote_script = f"""set -euo pipefail
echo "=== BEGIN_RUN ==="
if [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
    source /usr/local/Ascend/cann-9.2.2/set_env.sh
elif [ -f /usr/local/Ascend/cann/set_env.sh ]; then
    source /usr/local/Ascend/cann/set_env.sh
else
    echo "ERROR: CANN set_env.sh not found" >&2
    exit 2
fi
echo "ASCEND_HOME_PATH=${{ASCEND_HOME_PATH:-}}"
cd '{remote_dir}/ascend_a5_mem_microbench'
chmod +x build.sh run_suite.py
"""
    if args.mode in ("build", "build_and_run"):
        remote_script += f"""
echo "=== BUILD ==="
./build.sh .build '{remote_dir}/deep_gemm_inc'
"""
    if args.mode in ("run", "build_and_run"):
        remote_script += f"""
echo "=== RUN ==="
python3 run_suite.py --device {args.device} --step {args.step} --trials {args.trials} --out-dir results
mkdir -p '{nfs_out_dir}'
cp -f results/a5_mem_bench_step{args.step}_* '{nfs_out_dir}/' 2>/dev/null || true
echo "=== SAVED_NFS ==="
ls -lh '{nfs_out_dir}' | tail -n 5
"""

    r = subprocess.run(ssh_base + ["bash -s"], input=remote_script.encode("utf-8"), capture_output=True, timeout=480)
    so = clean(r.stdout.decode("utf-8", "ignore"))
    se = clean(r.stderr.decode("utf-8", "ignore"))

    idx = so.find("=== BEGIN_RUN ===")
    if idx != -1:
        so = so[idx:]

    # Save full output locally in green run directory
    out_dir = pathlib.Path.cwd() / "a5_bench_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "stdout.txt").write_text(so, encoding="utf-8")
    (out_dir / "stderr.txt").write_text(se, encoding="utf-8")

    if r.returncode != 0:
        msg = f"REMOTE_RC={r.returncode}\n--- STDERR (tail) ---\n{se[-2500:]}\n--- STDOUT (tail) ---\n{so[-2500:]}"
        print(msg, file=sys.stderr)
        return r.returncode

    # Direct-mode stdout must stay <= 65536 bytes and stderr must be empty
    encoded = so.encode("utf-8")
    if len(encoded) > 58000:
        # Keep build summary + full markdown tables (strip anything before === RUN === if needed)
        run_idx = so.find("# Ascend A5")
        if run_idx != -1:
            so = so[run_idx:]
        encoded = so.encode("utf-8")
        if len(encoded) > 58000:
            so = encoded[:57000].decode("utf-8", "ignore") + "\n...[truncated; full output saved in a5_bench_out/stdout.txt]..."
    print(so)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
