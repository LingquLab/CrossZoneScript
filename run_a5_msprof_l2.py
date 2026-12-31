#!/usr/bin/env python3
"""Run msprof L2Cache PMU counters on Step 0pmu (cold write L2First vs L2Last + ColStrip/Fixpipe 64M)."""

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
    remote_dir = "/tmp/a5_mem_bench_step0pmu"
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
cd /tmp/a5_mem_bench_step0pmu/ascend_a5_mem_microbench
chmod +x build.sh
./build.sh ./build /tmp/a5_mem_bench_step0pmu/deep_gemm_inc >&2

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
echo "=== MSPROF_HELP_L2 ==="
msprof --help 2>&1 | grep -iE 'l2|aic-metrics' | head -n 20 || true
L2_FLAG=""
if msprof --help 2>&1 | grep -q -- '--l2'; then
  L2_FLAG="--l2=on"
fi
echo "=== L2_FLAG=$L2_FLAG ==="
rm -rf /tmp/prof_l2_out
msprof --output=/tmp/prof_l2_out --aic-metrics=L2Cache $L2_FLAG --task-time=on \
  --application="./build/mem_microbench_host ./build/mem_microbench.o $IDLE_DEV --step 0pmu --trials 1" \
  > /tmp/prof_l2_app.stdout 2> /tmp/prof_l2_app.stderr || true

echo "=== MSPROF_STDERR_TAIL ==="
tail -n 15 /tmp/prof_l2_app.stderr || true

echo "=== APP_CSV ==="
grep -E "^(#PMU_CASE|Step0pmu)" /tmp/prof_l2_app.stdout || head -n 40 /tmp/prof_l2_app.stdout

echo "=== MSPROF_PARSE ==="
python3 - <<'PY'
import csv, glob, pathlib

# Collect ordered #PMU_CASE names
cases = []
for ln in pathlib.Path("/tmp/prof_l2_app.stdout").read_text(errors="ignore").splitlines():
    if ln.startswith("#PMU_CASE,"):
        parts = ln.split(",")
        cases.append(parts[2])

all_csvs = sorted(glob.glob("/tmp/prof_l2_out/**/*.csv", recursive=True))
summaries = sorted(glob.glob("/tmp/prof_l2_out/**/op_summary_*.csv", recursive=True))
l2_csvs = sorted(glob.glob("/tmp/prof_l2_out/**/*l2*.csv", recursive=True))
print("ALL_CSVS:", all_csvs[:25])
print("SUMMARY_FILES:", summaries)
print("L2_FILES:", l2_csvs)

for f in summaries:
    with open(f, newline="", encoding="utf-8", errors="replace") as fp:
        rd = csv.DictReader(fp)
        cols = rd.fieldnames or []
        print("ALL_COLS:", cols)
        keep = [c for c in cols if any(k in c.lower() for k in ("op name", "task duration", "l2", "hit", "miss", "victim", "read", "write", "aic_", "aiv_", "bw", "byte"))]
        print("COLS:", keep)
        rows = list(rd)
        bench_idx = 0
        for r in rows:
            oname = r.get("Op Name", "") or r.get("OP Name", "")
            if "mem_microbench_kernel" in oname:
                cname = cases[bench_idx] if bench_idx < len(cases) else f"case_{bench_idx}"
                bench_idx += 1
                vals = [f"{c}={r.get(c,'')}" for c in keep if c not in ("Op Name", "OP Name") and r.get(c, "") not in ("", "N/A")]
                print(f"PMU,{cname}," + ",".join(vals))

for f in l2_csvs:
    print(f"--- L2_FILE: {f} ---")
    txt = pathlib.Path(f).read_text(errors="ignore").splitlines()
    for ln in txt[:60]:
        print(ln)
PY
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
    print(so[:14000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
