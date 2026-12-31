#!/usr/bin/env python3
"""Run Step 0rev: MIX sanity, zero-cheat HBM R/W saturation & 2:1 proof, 0/50/100% pure cross-Die, and CMO E2E."""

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
    remote_dir = "/tmp/a5_mem_bench_step0rev"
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
cd /tmp/a5_mem_bench_step0rev/ascend_a5_mem_microbench
chmod +x build.sh
./build.sh ./build /tmp/a5_mem_bench_step0rev/deep_gemm_inc >&2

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
print(1 if 1 in idle else idle[0])
PY
)
echo "=== HW_ENV ==="
echo "IDLE_DEV=$IDLE_DEV"
npu-smi info -t board -i "$IDLE_DEV" 2>&1 | grep -iE "Chip|Firmware|Software|Product" || true
npu-smi info -t memory -i "$IDLE_DEV" 2>&1 | grep -iE "HBM|Clock|Capacity|Bandwidth|DDR" | head -n 12 || true
npu-smi info -t common -i "$IDLE_DEV" 2>&1 | grep -iE "HBM|Freq|Aicore" | head -n 12 || true
cat /usr/local/Ascend/ascend-toolkit/latest/version.cfg 2>/dev/null | head -n 5 || true
sha256sum ./build/mem_microbench.o ./build/mem_microbench_host

echo "=== STEP0REV_OUT ==="
./build/mem_microbench_host ./build/mem_microbench.o "$IDLE_DEV" --step 0rev --trials 7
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

    r = subprocess.run(ssh_base + ["bash -s"], input=remote_script.encode("utf-8"), capture_output=True, timeout=300)
    so = clean(r.stdout.decode("utf-8", "ignore"))
    se = clean(r.stderr.decode("utf-8", "ignore"))
    if r.returncode != 0:
        print(f"REMOTE_RC={r.returncode}\nSTDERR:\n{se[-2000:]}\nSTDOUT:\n{so[-2000:]}", file=sys.stderr)
        return r.returncode
    print(so[:14500])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
