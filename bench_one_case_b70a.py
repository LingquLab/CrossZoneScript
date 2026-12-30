#!/usr/bin/env python3
"""Connect to new ModelArts job b70ab04f (port 31266), check idle worker, and run 1 baseline case (T1-intra1-chunk256) with msprof."""

import json
import shlex
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import modelarts_workers as mw

ENTRY = {"user": "root", "host": "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com", "port": 31266}
KEY_PAIR = "public_huabei3_fp8"

REMOTE_SH = r"""
set -euo pipefail
echo "===ENV==="
hostname
cat /usr/local/Ascend/ascend-toolkit/latest/aarch64-linux/ascend_toolkit_install.info 2>/dev/null | grep -E "version|innerversion" || true
cat /usr/local/Ascend/driver/version.info 2>/dev/null | head -n 2 || true
grep -E "^Host ma-w|HostName " /root/.ssh/config 2>/dev/null | head -n 24 || true

# Check worker-0 NPU occupancy
BUSY=$(for d in 0 1 2 3 4 5 6 7; do npu-smi info -t proc-mem -i $d | grep -c "Process id" || true; done | awk '{s+=$1} END {print s+0}')
echo "W0_BUSY=$BUSY"
if [ "$BUSY" != "0" ]; then
  echo "W0_NOT_IDLE"
  for d in 0 1 2 3 4 5 6 7; do
    npu-smi info -t proc-mem -i $d | grep "Process id" || true
  done | head -n 10
  exit 0
fi

set +u
source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true
set -u
export PATH=/usr/local/Ascend/cann-9.2.2/bin:/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin:$PATH
export LD_LIBRARY_PATH=/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof/lib64:${LD_LIBRARY_PATH:-}

python3 - <<'PY'
import csv, json, math, os, re, shlex, shutil, socket, statistics, subprocess, time
from pathlib import Path

BINARY = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof/bin/tilexr_combine_ht_test"
MSPROF = "/usr/local/Ascend/cann-9.2.2/bin/msprof"
ROUTES = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261225_t1_t9_clock_34ce94e_msprof/routes_ep64.u8"
KERNEL = "tilexr_ep_combine_ht_intra_kernel"
WARMUP, ROUNDS = 5, 20
ITERATIONS = WARMUP + ROUNDS
BASE_TMP = Path("/tmp/tilexr/admin/b70a_baseline_chk")
if BASE_TMP.exists():
    shutil.rmtree(BASE_TMP, ignore_errors=True)
BASE_TMP.mkdir(parents=True, exist_ok=True)

def native_tasks(directory: Path, iterations: int, kernel: str):
    paths = sorted(directory.rglob("op_summary*.csv")) + sorted(directory.rglob("kernel_details*.csv"))
    for csv_path in paths:
        with csv_path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            fields = {n.lower().replace(" ", "").replace("_", ""): n for n in (reader.fieldnames or ())}
            name = fields.get("opname") or fields.get("name")
            start = fields.get("taskstarttime(us)") or fields.get("starttime(us)")
            dur = fields.get("taskduration(us)") or fields.get("duration(us)")
            if not (name and start and dur):
                continue
            rows = [(float(r[start]), float(r[dur])) for r in reader if kernel in r[name]]
        if len(rows) == iterations and all(math.isfinite(s) and math.isfinite(e) and e > 0 for s, e in rows):
            return sorted(rows)
    raise ValueError(f"expected {iterations} {kernel} tasks under {directory}")

def parse_acl(log_text: str, rank: int, mode: str, iterations: int):
    result = {}
    for line in log_text.splitlines():
        if not re.match(rf"^(?:world=\d+ )?rank={rank} ", line):
            continue
        fields = dict(f.split("=", 1) for f in line.split() if "=" in f)
        if fields.get("mode") != mode or fields.get("correctness") != "pass":
            continue
        result[int(fields["round"])] = float(fields.get("latency_us", fields.get("acl_us", "nan")))
    if sorted(result) != list(range(iterations)):
        raise ValueError(f"expected {iterations} rounds on rank {rank}, got {len(result)}")
    return result

env = dict(os.environ)
env["TILEXR_COMM_ID"] = "127.0.0.1:29500"
env["TILEXR_ENABLE_UDMA"] = "1"
env["ASCEND_SLOG_PRINT_TO_STDOUT"] = "0"
env["ASCEND_GLOBAL_LOG_LEVEL"] = "3"

t0 = time.monotonic()
procs = []
for rk in range(8):
    prof_dir = BASE_TMP / f"msprof_r{rk}"
    prof_dir.mkdir(parents=True, exist_ok=True)
    plog_dir = BASE_TMP / f"plog_r{rk}"
    plog_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        BINARY, "--mode", "send", "--world", "64", "--rank", str(rk), "--device", str(rk),
        "--domain", "209", "--tokens", "8192", "--hidden", "7168", "--topk", "6", "--experts", "256",
        "--iterations", str(ITERATIONS), "--verify", "auto", "--routes", ROUTES,
        "--local-comm", "1", "--intra-cores", "1", "--reduce-begin", "0",
        "--chunk", "256", "--splits", "1", "--wait", "0",
    ]
    ms_cmd = [MSPROF, "--application=" + shlex.join(cmd), "--task-time=on", f"--output={prof_dir}"]
    e = dict(env)
    e["ASCEND_PROCESS_LOG_PATH"] = str(plog_dir)
    out_f = (BASE_TMP / f"r{rk}.log").open("wb")
    p = subprocess.Popen(ms_cmd, env=e, stdout=out_f, stderr=subprocess.STDOUT)
    procs.append((rk, p, out_f, prof_dir))

rcs = []
for rk, p, out_f, _ in procs:
    rc = p.wait(timeout=180)
    out_f.close()
    rcs.append(rc)

if any(rc != 0 for rc in rcs):
    raise RuntimeError(f"non-zero rcs: {rcs}")

per_round_acl = {r: [] for r in range(ROUNDS)}
per_round_ker = {r: [] for r in range(ROUNDS)}
for rk, _, _, prof_dir in procs:
    txt = (BASE_TMP / f"r{rk}.log").read_text(errors="replace")
    acl = parse_acl(txt, rk, "send", ITERATIONS)
    tasks = native_tasks(prof_dir, ITERATIONS, KERNEL)
    for it in range(WARMUP, ITERATIONS):
        per_round_acl[it - WARMUP].append(acl[it])
        per_round_ker[it - WARMUP].append(tasks[it][1])

def stats(d):
    mx = sorted(max(d[r]) for r in range(ROUNDS))
    return {"min": round(mx[0], 3), "median": round(statistics.median(mx), 3), "p95": round(mx[18], 3), "max": round(mx[-1], 3)}

res = {
    "case_id": "T1-intra1-chunk256",
    "host": socket.gethostname(),
    "elapsed_sec": round(time.monotonic() - t0, 2),
    "kernel_us": stats(per_round_ker),
    "acl_us": stats(per_round_acl),
}
shutil.rmtree(BASE_TMP, ignore_errors=True)
print("BENCH_JSON:" + json.dumps(res))
PY
"""


def main():
    key_path = mw.find_private_key(KEY_PAIR)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        f"bash -lc {shlex.quote(REMOTE_SH)}",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
    print(json.dumps({"ok": r.returncode == 0, "rc": r.returncode, "out": r.stdout[-6000:], "err": r.stderr[-1000:]}, ensure_ascii=False))
    return 0 if r.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
