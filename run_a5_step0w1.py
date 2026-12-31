#!/usr/bin/env python3
"""Upload microbench to A5-C02B10-78 (141.61.55.78), build, pick an idle NPU, and run Step 0w1."""

import io
import pathlib
import re
import subprocess
import sys
import tarfile


def clean(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", "", s)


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
    host = "141.61.55.78"
    container = "a5_mm_26.3.0.B030"
    remote_dir = "/tmp/a5_mem_bench_step0w1"
    repo_root = pathlib.Path(__file__).resolve().parent
    key_path = str(pathlib.Path.home() / ".ssh" / "id_ed25519")

    ssh_base = [
        "ssh", "-T",
        "-i", key_path,
        "-o", "BatchMode=yes",
        "-o", "IdentitiesOnly=yes",
        "-o", "ConnectTimeout=15",
        "-o", "StrictHostKeyChecking=no",
        f"root@{host}",
    ]

    tar_bytes = make_tar_bytes(repo_root)
    upload_cmd = ssh_base + [
        f"rm -rf '{remote_dir}' && mkdir -p '{remote_dir}' && tar -xzf - -C '{remote_dir}' && echo UPLOAD_OK"
    ]
    r = subprocess.run(upload_cmd, input=tar_bytes, capture_output=True, timeout=60)
    so = clean(r.stdout.decode("utf-8", "ignore"))
    se = clean(r.stderr.decode("utf-8", "ignore"))
    if r.returncode != 0 or "UPLOAD_OK" not in so:
        print(f"UPLOAD_FAILED rc={r.returncode}\nSTDERR:\n{se[-1200:]}\nSTDOUT:\n{so[-800:]}", file=sys.stderr)
        return r.returncode or 1

    inner_script = r'''set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export ASCEND_HOME_PATH="${ASCEND_HOME_PATH:-/usr/local/Ascend/ascend-toolkit/latest}"
cd /tmp/a5_mem_bench_step0w1/ascend_a5_mem_microbench
chmod +x build.sh
./build.sh ./build /tmp/a5_mem_bench_step0w1/deep_gemm_inc >&2

IDLE_DEV=$(python3 - <<'PY'
import re, subprocess, sys
out = subprocess.check_output(["npu-smi", "info"], text=True, errors="replace")
all_devs = []
busy = set()
in_proc = False
for ln in out.splitlines():
    if "Process id" in ln and "Process name" in ln:
        in_proc = True
        continue
    if not in_proc:
        m = re.match(r"^\|\s*(\d+)\s*\|?\s*Ascend", ln)
        if m:
            all_devs.append(int(m.group(1)))
    else:
        m = re.match(r"^\|\s*(\d+)\b.*\|\s*(\d+)\s*\|", ln)
        if m:
            busy.add(int(m.group(1)))
idle = [d for d in all_devs if d not in busy]
if not idle:
    print("NO_IDLE_DEV", file=sys.stderr)
    sys.exit(3)
pref = 1 if 1 in idle else idle[0]
print(pref)
PY
)
echo "=== IDLE_DEV=$IDLE_DEV ==="
echo "=== CSV_BEGIN ==="
./build/mem_microbench_host ./build/mem_microbench.o "$IDLE_DEV" --step 0w1 --trials 5
echo "=== CSV_END ==="
'''

    remote_script = f"""set -euo pipefail
docker exec '{container}' rm -rf '{remote_dir}'
docker cp '{remote_dir}' '{container}:{remote_dir}'
cat <<'INNER_EOF' > '{remote_dir}/_run_inner.sh'
{inner_script}
INNER_EOF
docker cp '{remote_dir}/_run_inner.sh' '{container}:{remote_dir}/_run_inner.sh'
docker exec '{container}' bash '{remote_dir}/_run_inner.sh'
"""

    r = subprocess.run(ssh_base + ["bash -s"], input=remote_script.encode("utf-8"), capture_output=True, timeout=360)
    so = clean(r.stdout.decode("utf-8", "ignore"))
    se = clean(r.stderr.decode("utf-8", "ignore"))
    if r.returncode != 0:
        print(f"REMOTE_RC={r.returncode}\nSTDERR:\n{se[-2000:]}\nSTDOUT:\n{so[-2000:]}", file=sys.stderr)
        return r.returncode
    # Emit compact CSV (drop constant zero cols) so stdout stays well under direct-output size limit
    out_lines = []
    for ln in so.splitlines():
        if ln.startswith("step,"):
            out_lines.append("step,case_name,nc,bytes,p50,p95,skew,bw,aux_a,aux_b")
        elif ln.startswith("Step0w1_"):
            c = ln.split(",")
            if len(c) >= 16:
                out_lines.append(",".join([c[0], c[1], c[2], c[8], c[9], c[10], c[12], c[13], c[14], c[15]]))
            else:
                out_lines.append(ln)
        else:
            out_lines.append(ln)
    print("\n".join(out_lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
