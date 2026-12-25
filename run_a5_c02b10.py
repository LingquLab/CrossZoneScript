#!/usr/bin/env python3
"""Upload 486ea6e microbench to A5-C02B10-78 (141.61.55.78), build on CANN 9.2.2, and run run_full_all.sh."""

import argparse
import io
import json
import pathlib
import re
import subprocess
import sys
import tarfile


def clean(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def make_tar_bytes(repo_root: pathlib.Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for rel_dir in ("ascend_a5_mem_microbench", "deep_gemm_inc"):
            base = repo_root / rel_dir
            for p in sorted(base.rglob("*")):
                if p.is_file() and "results" not in p.parts:
                    arc = p.relative_to(repo_root).as_posix()
                    data = p.read_bytes()
                    if p.suffix in (".sh", ".py", ".hpp", ".cpp", ".asc", ".md"):
                        data = data.replace(b"\r\n", b"\n")
                    ti = tarfile.TarInfo(name=arc)
                    ti.size = len(data)
                    ti.mode = 0o755 if p.suffix in (".sh", ".py") else 0o644
                    tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="141.61.55.78")
    parser.add_argument("--tag", default="env2_950dt")
    parser.add_argument("--device", type=int, default=1)
    parser.add_argument("--trials", type=int, default=7)
    parser.add_argument("--args-file", default=None)
    args, _ = parser.parse_known_args()
    if args.args_file and pathlib.Path(args.args_file).is_file():
        overrides = json.loads(pathlib.Path(args.args_file).read_text(encoding="utf-8"))
        for k, v in overrides.items():
            if hasattr(args, k):
                setattr(args, k, v)

    repo_root = pathlib.Path(__file__).resolve().parent
    key_path = str(pathlib.Path.home() / ".ssh" / "id_ed25519")
    remote_dir = "/tmp/a5_mem_bench_486ea6e"

    ssh_base = [
        "ssh", "-T",
        "-i", key_path,
        "-o", "BatchMode=yes",
        "-o", "IdentitiesOnly=yes",
        "-o", "ConnectTimeout=15",
        "-o", "StrictHostKeyChecking=no",
        f"root@{args.host}",
    ]

    tar_bytes = make_tar_bytes(repo_root)
    upload_cmd = ssh_base + [f"rm -rf '{remote_dir}' && mkdir -p '{remote_dir}' && tar -xzf - -C '{remote_dir}' && echo UPLOAD_OK"]
    r = subprocess.run(upload_cmd, input=tar_bytes, capture_output=True, timeout=60)
    so = clean(r.stdout.decode("utf-8", "ignore"))
    se = clean(r.stderr.decode("utf-8", "ignore"))
    if r.returncode != 0 or "UPLOAD_OK" not in so:
        print(f"UPLOAD_FAILED rc={r.returncode}\nSTDERR:\n{se[-1500:]}\nSTDOUT:\n{so[-1000:]}", file=sys.stderr)
        return r.returncode or 1

    remote_script = f"""set -euo pipefail
SET_ENV=""
for cand in /usr/local/Ascend/cann-9.2.2/set_env.sh /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/cann-*/set_env.sh; do
    if [ -f "$cand" ]; then
        SET_ENV="$cand"
        break
    fi
done
if [ -z "$SET_ENV" ]; then
    echo "ERROR: set_env.sh not found under /usr/local/Ascend" >&2
    ls -la /usr/local/Ascend /usr/local/Ascend/cann* /usr/local/Ascend/ascend-toolkit* 2>&1 >&2 || true
    docker ps --format '{{{{.Names}}}} {{{{.Image}}}} {{{{.Status}}}}' 2>&1 >&2 || true
    exit 2
fi
echo "Using SET_ENV=$SET_ENV"
source "$SET_ENV"
cd '{remote_dir}/ascend_a5_mem_microbench'
chmod +x build.sh run_suite.py run_full_all.sh
./run_full_all.sh --tag '{args.tag}' --device {args.device} --trials {args.trials} --dg-inc '{remote_dir}/deep_gemm_inc'
OUT_DIR=$(ls -dt results/{args.tag}_* | head -n 1)
echo "=== OUT_DIR=$OUT_DIR ==="
echo "=== FAILED_LOGS ==="
for f in "$OUT_DIR"/step_*/stderr.log; do
    if [ -s "$f" ]; then
        echo "--- $f ---"
        tail -n 15 "$f"
    fi
done
echo "=== FULL_ALL_MD_BEGIN ==="
cat "$OUT_DIR/full_all.md"
echo "=== FULL_ALL_MD_END ==="
"""

    r = subprocess.run(ssh_base + ["bash -s"], input=remote_script.encode("utf-8"), capture_output=True, timeout=600)
    so = clean(r.stdout.decode("utf-8", "ignore"))
    se = clean(r.stderr.decode("utf-8", "ignore"))

    out_dir = pathlib.Path.cwd() / "a5_env2_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "stdout.txt").write_text(so, encoding="utf-8")
    (out_dir / "stderr.txt").write_text(se, encoding="utf-8")

    # Also pull full_all.csv and env_meta.txt into green a5_env2_out for safekeeping
    m = re.search(r"=== OUT_DIR=(\S+) ===", so)
    if m:
        rel_out = m.group(1)
        for fname in ("full_all.md", "full_all.csv", "env_meta.txt"):
            rc_pull = subprocess.run(
                ssh_base + [f"cat '{remote_dir}/ascend_a5_mem_microbench/{rel_out}/{fname}' 2>/dev/null || true"],
                capture_output=True, timeout=30
            )
            (out_dir / fname).write_bytes(rc_pull.stdout)

    if r.returncode != 0:
        msg = f"REMOTE_RC={r.returncode}\n--- STDERR (tail) ---\n{se[-2500:]}\n--- STDOUT (tail) ---\n{so[-2500:]}"
        print(msg, file=sys.stderr)
        return r.returncode

    # Return summary + full_all.md (bounded to <= 58 KB for direct mode)
    md_path = out_dir / "full_all.md"
    md_text = clean(md_path.read_text(encoding="utf-8", errors="ignore")) if md_path.is_file() else ""
    summary_lines = [ln for ln in so.splitlines() if any(k in ln for k in ("DONE!", "Env Meta", "Full CSV", "Full MD", "Passed", "Failed", "[OK]", "[WARN]", "=== OUT_DIR="))]
    header = "\n".join(summary_lines)
    combined = header + "\n\n" + md_text
    enc = combined.encode("utf-8")
    if len(enc) > 58000:
        # Print header + size info + first 55KB of full_all.md; rest can be fetched via read-only EXEC
        combined = header + f"\n[FULL_MD_BYTES={len(md_text.encode('utf-8'))} SAVED_AT={md_path}]\n\n" + enc[:55000].decode("utf-8", "ignore") + "\n...[TRUNCATED]..."
    print(combined)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
