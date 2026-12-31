#!/usr/bin/env python3
"""Audit verification: llvm-objdump RED/ATOM disassembly + soc_pmu raw L2 counters + WBH/IDS PMU + CMO latency."""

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
    remote_dir = "/tmp/a5_mem_bench_audit"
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
cd /tmp/a5_mem_bench_audit/ascend_a5_mem_microbench
chmod +x build.sh
./build.sh ./build /tmp/a5_mem_bench_audit/deep_gemm_inc >&2

echo "=== DISASM_ATOM_RED ==="
OBJDUMP=$(command -v llvm-objdump || find /usr/local/Ascend -name llvm-objdump 2>/dev/null | head -n 1 || true)
echo "OBJDUMP=$OBJDUMP"
if [ -n "$OBJDUMP" ]; then
  "$OBJDUMP" -d ./build/mem_microbench.o > /tmp/audit_disasm.txt 2>&1 || true
  python3 - <<'PY'
import pathlib, re
txt = pathlib.Path("/tmp/audit_disasm.txt").read_text(errors="ignore")
lines = txt.splitlines()
print("DISASM_TOTAL_LINES:", len(lines))
# 1. Print all symbol headers matching atomic / scatter
syms = [(i, l) for i, l in enumerate(lines) if re.match(r"^[0-9a-f]+\s+<.*>:", l)]
print("MATCHING_SYMS:")
for idx, (li, l) in enumerate(syms):
    if any(k in l.lower() for k in ("atomic", "scatter", "step0w1")):
        end = syms[idx + 1][0] if idx + 1 < len(syms) else len(lines)
        print(f"  SYM L{li}..{end}: {l}")
        for sub in lines[li:min(end, li + 90)]:
            if any(k in sub.upper() for k in ("ATOM", "RED", "LDG", "STG", "CAS", "ADD")) or sub == l:
                print("    ", sub)

# 2. Search ALL occurrences of ATOM / RED instructions in the whole binary
hits = [l for l in lines if re.search(r"\b(ATOM|RED|ATMG|REDG)\b|\b(atom|red)\.", l, re.I)]
print(f"ALL_ATOM_RED_INSNS ({len(hits)}):")
for h in hits[:60]:
    print("  ", h)
PY
fi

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
echo "=== IDLE_DEV=$IDLE_DEV ==="
rm -rf /tmp/prof_audit_out
msprof --output=/tmp/prof_audit_out --aic-metrics=L2Cache --l2=on --task-time=on \
  --application="./build/mem_microbench_host ./build/mem_microbench.o $IDLE_DEV --step 0audit" \
  > /tmp/prof_audit.stdout 2> /tmp/prof_audit.stderr || true

echo "=== APP_CSV ==="
grep -E "^(#PMU_CASE|#CMO_TIME|Step0audit)" /tmp/prof_audit.stdout || head -n 40 /tmp/prof_audit.stdout

echo "=== MSPROF_AUDIT_PARSE ==="
python3 - <<'PY'
import csv, glob, pathlib

cases = []
for ln in pathlib.Path("/tmp/prof_audit.stdout").read_text(errors="ignore").splitlines():
    if ln.startswith("#PMU_CASE,"):
        cases.append(ln.split(",")[2])

summaries = sorted(glob.glob("/tmp/prof_audit_out/**/op_summary_*.csv", recursive=True))
l2_csvs = sorted(glob.glob("/tmp/prof_audit_out/**/*l2_cache*.csv", recursive=True))
soc_csvs = sorted(glob.glob("/tmp/prof_audit_out/**/*soc_pmu*.csv", recursive=True))

for f in summaries:
    print("--- OP_SUMMARY ---")
    with open(f, newline="", encoding="utf-8", errors="replace") as fp:
        rd = csv.DictReader(fp)
        cols = rd.fieldnames or []
        keep = [c for c in cols if any(k in c.lower() for k in ("task id", "task duration", "aiv_time", "aiv_read_local_l2", "aiv_write_local_l2"))]
        bidx = 0
        for r in rd:
            oname = r.get("Op Name", "") or r.get("OP Name", "")
            if "mem_microbench_kernel" in oname:
                cname = cases[bidx] if bidx < len(cases) else f"case_{bidx}"
                bidx += 1
                vals = [f"{c}={r.get(c,'')}" for c in keep]
                print(f"OP,{cname}," + ",".join(vals))

for f in l2_csvs:
    print("--- L2_CACHE_CSV ---")
    for ln in pathlib.Path(f).read_text(errors="ignore").splitlines():
        if "mem_microbench_kernel" in ln or ln.startswith("Device_id"):
            print(ln)

for f in soc_csvs:
    print("--- SOC_PMU_CSV ---")
    lines = pathlib.Path(f).read_text(errors="ignore").splitlines()
    print(f"SOC_TOTAL_LINES={len(lines)}")
    for ln in lines[:10]:
        print(ln)
    # Match only mem_microbench_kernel rows if Op Name exists, else first 40 lines
    matched = [ln for ln in lines[1:] if "mem_microbench_kernel" in ln]
    if matched:
        print(f"SOC_MATCHED={len(matched)}")
        for ln in matched[:60]:
            print(ln)
    else:
        for ln in lines[10:45]:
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
