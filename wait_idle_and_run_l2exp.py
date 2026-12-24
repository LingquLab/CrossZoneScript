#!/usr/bin/env python3
"""Run T1..T6 --gmm-opt L2 bypass & Fixpipe experiment matrix on 64P ModelArts cluster:
1. Poll D:\\4_脚本工具\\check_npu_idle.py until all 64 NPUs have no external workload (2 consecutive polls).
2. Stop train.py placeholders across the 8 workers ONCE.
3. Run each case sequentially using the exact parameters from 测试协同文档.md (--verify 1 --profile 1 --cold-l2 1),
   parsing profile_cluster_summary.json + chrome_trace_slowest_rank*.json on worker-0.
4. Always restore train.py placeholders in finally.
5. Pull all passing cases' profiling dirs into Downloads\\<local_base_name>\\<subdir> with SHA256 verification.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import time

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import ma_cluster_exec  # noqa: E402

CHECKER_PATH = Path("D:/4_脚本工具/check_npu_idle.py")
WORKER_INFO_PATH = Path("D:/4_脚本工具/worker_info.json")


def fail(payload: dict) -> int:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    enc = text.encode("utf-8")
    if len(enc) > 2700:
        text = enc[:2650].decode("utf-8", errors="ignore") + "...[truncated]"
    sys.stderr.write(text + "\n")
    return 1


FLEX_WORKERS_RUNNER = r'''
import base64, concurrent.futures, json, os, subprocess, time

workers = __WORKERS__
bash_b64 = __BASH_B64__
worker_timeout = __WORKER_TIMEOUT__
per_worker_out_limit = __OUT_LIMIT__
t0 = time.monotonic()

def run_one(item):
    rank, w = item
    name = w["name"]
    host = w.get("ssh_target") or w["ip"]
    port = int(w["port"])
    wt0 = time.monotonic()
    remote_bash = (
        f"export MA_NODE_RANK={rank} MA_WORKER_NAME={name} MA_WORKER_IP={host}; "
        f"bash -lc \"$(echo {bash_b64} | base64 -d)\""
    )
    if name == "worker-0":
        cmd = ["bash", "-lc", remote_bash]
    else:
        cmd = [
            "ssh", "-n", "-p", str(port),
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            f"root@{host}", remote_bash,
        ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=worker_timeout)
        out = proc.stdout.replace("\r\n", "\n")
        err = proc.stderr.replace("\r\n", "\n")
        return {
            "name": name,
            "node_rank": rank,
            "ip": host,
            "port": port,
            "ok": proc.returncode == 0,
            "rc": proc.returncode,
            "elapsed_s": round(time.monotonic() - wt0, 2),
            "stdout": out[-per_worker_out_limit:] if len(out) > per_worker_out_limit else out,
            "stderr": err[-2000:] if len(err) > 2000 else err,
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
        err = (exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
        return {
            "name": name,
            "node_rank": rank,
            "ip": host,
            "port": port,
            "ok": False,
            "rc": None,
            "elapsed_s": round(time.monotonic() - wt0, 2),
            "stdout": out[-1500:],
            "stderr": err[-1500:],
            "timed_out": True,
        }

with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(workers))) as ex:
    results = list(ex.map(run_one, enumerate(workers)))

payload = {
    "all_ok": all(r["ok"] for r in results),
    "remote_elapsed_s": round(time.monotonic() - t0, 2),
    "workers": results,
}
print("__MA_EXEC_JSON__" + json.dumps(payload, ensure_ascii=False))
'''


def run_all_workers(ssh_bin: str, entry: dict, key_file: Path, workers: list[dict], script: str,
                    timeout: int, worker_timeout: int, out_limit: int = 12000) -> dict:
    bash_b64 = base64.b64encode(script.encode("utf-8")).decode("ascii")
    py_src = (
        FLEX_WORKERS_RUNNER
        .replace("__WORKERS__", repr(workers))
        .replace("__BASH_B64__", repr(bash_b64))
        .replace("__WORKER_TIMEOUT__", repr(worker_timeout))
        .replace("__OUT_LIMIT__", repr(out_limit))
    )
    py_b64 = base64.b64encode(py_src.encode("utf-8")).decode("ascii")
    remote_cmd = f"python3 -c \"import base64; exec(base64.b64decode('{py_b64}').decode('utf-8'))\""
    res = ma_cluster_exec.run_entry_ssh(ssh_bin, entry, key_file, remote_cmd, timeout=timeout)
    lines = [ln for ln in res["stdout"].splitlines() if ln.startswith("__MA_EXEC_JSON__")]
    if not lines:
        return {
            "all_ok": False,
            "ssh_rc": res["rc"],
            "timed_out": res["timed_out"],
            "stderr": res["stderr"][-800:],
            "stdout": res["stdout"][-500:],
            "workers": [],
        }
    data = json.loads(lines[-1].removeprefix("__MA_EXEC_JSON__"))
    data["entry_elapsed_s"] = res["elapsed_s"]
    return data


POLL_NPU_SCRIPT = r'''python3 - <<'PY'
import json, os, re, subprocess
out = subprocess.check_output(['npu-smi', 'info'], text=True, errors='replace')
idle = out.count('No running processes found in NPU')
procs = {}
busy_npus = set()
for ln in out.splitlines():
    m = re.match(r'^\|\s*(\d+)\s+\|\s*(\d+)\s+\|\s*(\S+)\s+\|', ln)
    if m:
        npu_id, pid, name = int(m.group(1)), m.group(2), m.group(3)
        busy_npus.add(npu_id)
        try:
            cmd = open(f'/proc/{pid}/cmdline', 'rb').read().decode('utf-8', 'ignore').replace('\x00', ' ')
            if 'synthetic-training' in cmd and 'train.py' in cmd:
                name = 'train.py(placeholder)'
        except Exception:
            pass
        procs[name] = procs.get(name, 0) + 1
total = idle + len(busy_npus)
if total == 0:
    total = 8
print("__POLL_W__" + json.dumps({"name": os.environ.get("MA_WORKER_NAME"), "idle": idle, "total": total, "busy_procs": procs}))
PY
'''


def poll_workers_via_ssh(ssh_bin: str, entry: dict, key_file: Path, workers: list[dict], timeout: int = 45) -> dict:
    res = run_all_workers(ssh_bin, entry, key_file, workers, POLL_NPU_SCRIPT, timeout=timeout, worker_timeout=25, out_limit=1000)
    if not res.get("workers"):
        return {"ok": False, "error": res.get("stderr") or "poll ssh failed"}
    wlist = []
    strict_idle = 0
    for w in res["workers"]:
        lines = [ln for ln in (w.get("stdout") or "").splitlines() if ln.startswith("__POLL_W__")]
        if w.get("ok") and lines:
            info = json.loads(lines[-1].removeprefix("__POLL_W__"))
            info["ok"] = True
            strict_idle += int(info.get("idle", 0))
            wlist.append(info)
        else:
            wlist.append({"name": w["name"], "ok": False, "error": (w.get("stderr") or f"rc={w.get('rc')}")[-160:]})
    return {"ok": True, "idle_npus": strict_idle, "workers": wlist}


def analyze_poll(data: dict) -> tuple[bool, int, int, dict]:
    if not data.get("ok"):
        return False, 0, 0, {"poll_error": data.get("error", "unknown")}
    workers = data.get("workers") or []
    external_busy = {}
    ready_npus = 0
    total_npus = 0
    for w in workers:
        if not w.get("ok"):
            external_busy[w["name"]] = {"error": w.get("error", "unreachable")}
            continue
        t = int(w.get("total") or 0)
        total_npus += t
        busy = w.get("busy_procs") or {}
        non_ph = {k: v for k, v in busy.items() if k != "train.py(placeholder)"}
        if non_ph:
            external_busy[w["name"]] = non_ph
        else:
            ready_npus += t
    all_ready = (len(workers) == 8 and total_npus == 64 and ready_npus == 64 and not external_busy)
    return all_ready, ready_npus, total_npus, external_busy


STOP_TRAIN_SCRIPT = r'''set -euo pipefail
pkill -TERM -f '[s]ynthetic-training-20261221T022447Z/train.py' || true
for i in $(seq 1 25); do
  IDLE=$(npu-smi info | grep -c 'No running processes found in NPU' || true)
  if [ "$IDLE" -eq 8 ]; then
    echo "WORKER=$MA_WORKER_NAME IDLE_NPUS=8 WAIT_S=$i"
    exit 0
  fi
  if [ "$i" -eq 15 ]; then
    pkill -KILL -f '[s]ynthetic-training-20261221T022447Z/train.py' || true
  fi
  sleep 1
done
IDLE=$(npu-smi info | grep -c 'No running processes found in NPU' || true)
echo "WORKER=$MA_WORKER_NAME IDLE_NPUS=$IDLE"
npu-smi info | grep -A 12 'Process id' | head -n 14 || true
test "$IDLE" -eq 8
'''


PARSE_CASE_PY = r'''
import glob, json, os, re, sys

log_path, prof_dir = sys.argv[1], sys.argv[2]
out = {"log_path": log_path, "prof_dir": prof_dir}

txt = open(log_path, "r", encoding="utf-8", errors="replace").read() if os.path.isfile(log_path) else ""
verify_lines = [ln.strip() for ln in txt.splitlines() if ln.startswith("FULL5_VERIFY")]
bench_lines = [ln.strip() for ln in txt.splitlines() if ln.startswith("FULL5_BENCH_SUMMARY")]
config_lines = [ln.strip() for ln in txt.splitlines() if ln.startswith("FULL5_CONFIG")]
out["verify_lines"] = verify_lines
out["bench_summary"] = bench_lines[-1] if bench_lines else ""
out["config_line"] = config_lines[-1] if config_lines else ""

# Extract bench numbers
if out["bench_summary"]:
    bm = {}
    for k, v in re.findall(r'(\w+)=([0-9.]+)', out["bench_summary"]):
        try:
            bm[k] = float(v) if "." in v else int(v)
        except Exception:
            pass
    out["bench_nums"] = bm

# Parse profile_cluster_summary.json
sum_path = os.path.join(prof_dir, "profile_cluster_summary.json")
if os.path.isfile(sum_path):
    cs = json.load(open(sum_path, "r", encoding="utf-8"))
    ranks = cs.get("ranks") or []
    if ranks:
        keys = [
            "total_wall_us", "acl_event_us", "d_end_us", "d_first_routed_x_us",
            "d_send_env_us", "d_recv_copy_us", "d_wait_free_us",
            "w_end_us", "w_first_ready_us", "w_last_ready_us", "w_expand_mean_us", "w_wait_wfree_us", "w_util_pct",
            "g_end_us", "g_first_tile_us", "g_first_gmm2_us", "g_busy_mean_us",
            "g_gmm1_mean_us", "g_gmm2_mean_us", "g_shared_mean_us",
            "g_act_wait_mean_us", "g_aic_util_pct",
            "s_end_us", "s_active_mean_us", "s_util_pct",
            "c_end_us", "c_first_send_us", "c_data_done_us", "c_notify_done_us",
            "c_first_reduce_us", "c_reduce_done_us",
            "gap_g_to_c_data_us", "gap_c_net_wait_us", "gap_c_reduce_us", "gap_c_tail_us",
        ]
        stats = {}
        for k in keys:
            vals = [float(r[k]) for r in ranks if k in r]
            if vals:
                stats[k] = {
                    "mean": round(sum(vals) / len(vals), 3),
                    "min": round(min(vals), 3),
                    "max": round(max(vals), 3),
                }
        slow = max(ranks, key=lambda r: float(r.get("total_wall_us", 0.0)))
        fast = min(ranks, key=lambda r: float(r.get("total_wall_us", 0.0)))
        out["cluster_summary"] = {
            "world_size": len(ranks),
            "epoch": slow.get("epoch"),
            "slowest_rank": slow.get("rank"),
            "slowest_wall_us": round(float(slow.get("total_wall_us", 0.0)), 3),
            "fastest_rank": fast.get("rank"),
            "fastest_wall_us": round(float(fast.get("total_wall_us", 0.0)), 3),
            "skew_us": round(float(slow.get("total_wall_us", 0.0)) - float(fast.get("total_wall_us", 0.0)), 3),
            "stats": stats,
        }

# Parse chrome_trace_slowest_rank*.json (and rank0) for G:FixSync, W1/W2_Expand, G_Idle_*
def parse_trace(path):
    if not os.path.isfile(path):
        return None
    tr = json.load(open(path, "r", encoding="utf-8"))
    evs = tr.get("traceEvents") or []
    agg = {}
    for ev in evs:
        if ev.get("ph") != "X":
            continue
        key = f"{ev.get('cat','')}:{ev.get('name','')}"
        dur = float(ev.get("dur", 0.0))
        a = agg.get(key)
        if a is None:
            agg[key] = [1, dur]
        else:
            a[0] += 1
            a[1] += dur
    want = [
        "G:FixSync", "G:GMM1", "G:GMM2", "G:SharedGMM1", "G:SharedGMM2",
        "G:ActWait", "G:Mte2Retire",
        "G:G_Idle_WaitW1", "G:G_Idle_WaitW2", "G:G_Idle_WaitW1W2",
        "G:G_Idle_WaitX", "G:G_Idle_Tail",
        "W:W1_Expand", "W:W2_Expand", "W:W_WaitWFree", "W:W_BarrierWait",
    ]
    res = {"file": os.path.basename(path)}
    for k in want:
        if k in agg:
            cnt, tot_us = agg[k]
            denom = 32.0 if k.startswith("G:") else 16.0
            res[k] = {
                "cnt": cnt,
                "sum_ms": round(tot_us / 1000.0, 4),
                "per_core_us": round(tot_us / denom, 3),
                "mean_us": round(tot_us / cnt, 3) if cnt else 0.0,
            }
    return res

slow_traces = sorted(glob.glob(os.path.join(prof_dir, "chrome_trace_slowest_rank*.json")))
if slow_traces:
    out["slowest_trace"] = parse_trace(slow_traces[-1])
r0_trace = os.path.join(prof_dir, "chrome_trace_rank0_rank0.json")
if os.path.isfile(r0_trace):
    out["rank0_trace"] = parse_trace(r0_trace)

out["profile_files"] = sorted(
    f for f in os.listdir(prof_dir) if os.path.isfile(os.path.join(prof_dir, f))
) if os.path.isdir(prof_dir) else []

print("__CASE_METRICS__" + json.dumps(out, ensure_ascii=False, separators=(",", ":")))
'''


def make_case_script(case_id: str, subdir: str, gmm_opt: int | None, domain: int,
                     repo_dir: str, build_subdir: str, out_base: str,
                     master_addr: str, master_port: int, job_id: str, run_root: str,
                     verify: int = 1, extra_args: list[str] | None = None) -> str:
    parse_b64 = base64.b64encode(PARSE_CASE_PY.encode("utf-8")).decode("ascii")
    prof_dir = f"{out_base}/{subdir}"
    gmm_opt_arg = f"  --gmm-opt {gmm_opt} \\\n" if gmm_opt is not None else ""
    extra_str = ("  " + " ".join(extra_args) + " \\\n") if extra_args else ""
    return f'''set -euo pipefail
IDLE_LINES=$(npu-smi info | grep -c 'No running processes found in NPU' || true)
if [ "$IDLE_LINES" -ne 8 ]; then
  echo "NOT_IDLE worker=$MA_WORKER_NAME idle=$IDLE_LINES"
  npu-smi info | grep -A 12 'Process id' | head -n 14 || true
  exit 2
fi
REPO={repo_dir}
BUILD_DIR="$REPO/{build_subdir}"
LOCAL_ROOT=/tmp/tilexr/hapi-hzy/ma-job-{job_id}
RUN_ROOT={run_root}
LOG_ROOT="$LOCAL_ROOT/runtime_logs/l2exp_{case_id}"
PROF_DIR={prof_dir}
mkdir -p "$LOCAL_ROOT/pycache" "$LOCAL_ROOT/jit_cache" "$LOCAL_ROOT/plog_l2exp_{case_id}" "$LOG_ROOT" "$PROF_DIR"
rm -f "$PROF_DIR"/chrome_trace_*.json "$PROF_DIR"/profile_cluster_summary.json 2>/dev/null || true
export PYTHONPYCACHEPREFIX="$LOCAL_ROOT/pycache"
export ASCEND_CACHE_PATH="$LOCAL_ROOT/jit_cache"
export ASCEND_PROCESS_LOG_PATH="$LOCAL_ROOT/plog_l2exp_{case_id}"
set +u
source /usr/local/Ascend/cann-9.2.2/set_env.sh
set -u
ls "$BUILD_DIR" >/dev/null
cd "$REPO"

python3 tests/megamoe_pooled/run_full5_distributed.py \\
  --build-dir "$BUILD_DIR" \\
  --nnodes 8 --node-rank "$MA_NODE_RANK" --local-ranks 8 \\
  --master-addr {master_addr} --master-port {master_port} --domain {domain} \\
  --log-dir "$LOG_ROOT" \\
  --tokens 1024 --local-experts 6 --topk 6 --shared 1 \\
  --verify {verify} --warmup 5 --iterations 25 \\
  --clock-align 1 --cold-l2 1 --profile 1 \\
{extra_str}{gmm_opt_arg}  --profile-dir "$PROF_DIR" \\
  --timeout 300 >/tmp/l2exp_{case_id}_n${{MA_NODE_RANK}}.out

if [ "$MA_NODE_RANK" -eq 0 ]; then
  D_LOG=$(ls -1dt "$LOG_ROOT"/full5-node0-* | head -n 1)
  python3 -c "import base64,sys; exec(base64.b64decode('{parse_b64}').decode('utf-8'))" "$D_LOG/rank_0.log" "$PROF_DIR"
else
  echo "NODE_${{MA_NODE_RANK}}_{case_id}_PASS"
fi
'''


def make_restart_train_script(train_dir: str = "", train_duration: str = "43200") -> str:
    tdir = train_dir or "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
    return f'''set -euo pipefail
DIR={tdir}
PY=/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3
set +u
source /usr/local/Ascend/cann-9.2.2/set_env.sh
set -u
cd "$DIR"
EXISTING=$(pgrep -fc '[s]ynthetic-training-20261221T022447Z/train.py' || true)
if [ "$EXISTING" -lt 8 ]; then
  pkill -TERM -f '[s]ynthetic-training-20261221T022447Z/train.py' || true
  sleep 2
  for d in 0 1 2 3 4 5 6 7; do
    nohup "$PY" "$DIR/train.py" "$d" {train_duration} </dev/null >>"$DIR/rank${{d}}.log" 2>&1 &
  done
  sleep 8
fi
PROC_CNT=$(pgrep -fc '[s]ynthetic-training-20261221T022447Z/train.py' || true)
NPU_CNT=$(npu-smi info | grep -c 'python3' || true)
echo "WORKER=$MA_WORKER_NAME TRAIN_PROCS=$PROC_CNT NPU_ACTIVE=$NPU_CNT"
test "$PROC_CNT" -eq 8
test "$NPU_CNT" -ge 8
'''


def pull_subdirs_untruncated(ssh_bin: str, entry: dict, key_file: Path,
                             remote_base: str, subdirs: list[str], local_base_name: str) -> dict:
    remote_py = (
        "import base64,hashlib,io,json,os,tarfile\n"
        f"base={remote_base!r}\n"
        f"subs={subdirs!r}\n"
        "shas={}\n"
        "buf=io.BytesIO()\n"
        "tf=tarfile.open(fileobj=buf,mode='w:gz')\n"
        "for sub in subs:\n"
        "    d=os.path.join(base, sub)\n"
        "    if not os.path.isdir(d): continue\n"
        "    for f in sorted(os.listdir(d)):\n"
        "        p=os.path.join(d, f)\n"
        "        if os.path.isfile(p):\n"
        "            rel=f'{sub}/{f}'\n"
        "            shas[rel]=hashlib.sha256(open(p,'rb').read()).hexdigest()\n"
        "            tf.add(p, arcname=rel)\n"
        "tf.close()\n"
        "print('__PULL_JSON__'+json.dumps({'shas':shas,'b64':base64.b64encode(buf.getvalue()).decode('ascii')}))\n"
    )
    b64_py = base64.b64encode(remote_py.encode("utf-8")).decode("ascii")
    remote_cmd = f"python3 -c \"import base64; exec(base64.b64decode('{b64_py}').decode('utf-8'))\""
    cmd = [
        ssh_bin, "-n",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-i", str(key_file),
        "-p", str(entry["port"]),
        f"{entry['user']}@{entry['host']}",
        remote_cmd,
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    lines = [ln for ln in p.stdout.splitlines() if ln.startswith("__PULL_JSON__")]
    if p.returncode != 0 or not lines:
        return {"ok": False, "rc": p.returncode, "error": p.stderr.strip()[-400:] or "missing __PULL_JSON__"}
    payload = json.loads(lines[-1].removeprefix("__PULL_JSON__"))
    shas = payload["shas"]
    raw_tar = base64.b64decode(payload["b64"])
    dest_root = Path.home() / "Downloads" / local_base_name
    dest_root.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r:gz") as tf:
        for m in tf.getmembers():
            parts = m.name.split("/")
            if not m.isfile() or len(parts) != 2 or any(x in ("", ".", "..") or "\\" in x for x in parts):
                raise RuntimeError(f"Unsafe archive member: {m.name}")
            target = dest_root / parts[0] / parts[1]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(tf.extractfile(m).read())
    verified = {}
    for rel, exp in sorted(shas.items()):
        sub, fname = rel.split("/")
        fp = dest_root / sub / fname
        act = hashlib.sha256(fp.read_bytes()).hexdigest()
        if act != exp:
            return {"ok": False, "error": f"sha mismatch on {rel}"}
        verified.setdefault(sub, []).append({"file": fname, "bytes": fp.stat().st_size, "sha256": act})
    return {
        "ok": True,
        "remote_base": remote_base,
        "local_base": str(dest_root),
        "compressed_bytes": len(raw_tar),
        "subdir_count": len(verified),
        "subdirs": verified,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))

    cases = args["cases"]
    repo_dir = args["repo_dir"]
    build_subdir = args["build_subdir"]
    out_base = args["out_base"]
    local_base_name = args["local_base_name"]
    master_port = int(args.get("master_port", 29700))
    max_wait_s = int(args.get("max_wait_seconds", 1200))
    poll_interval_s = int(args.get("poll_interval_seconds", 5))
    stable_required = int(args.get("stable_polls", 2))

    cfg = json.loads(WORKER_INFO_PATH.read_text(encoding="utf-8-sig"))
    job_id = args.get("job_id") or cfg["job_id"]
    run_root = args.get("run_root") or f"/mnt/sfsturbo/tilexr/workspaces/hapi-hzy/runs/ma-job-{job_id}"
    train_dir = args.get("train_dir", "")
    train_duration = str(args.get("train_duration", "43200"))
    restart_train_script = make_restart_train_script(train_dir, train_duration)
    entry = cfg["entry"]
    workers = args.get("workers") or cfg["workers"]
    master_addr = workers[0]["ip"]
    key_file = ma_cluster_exec.locate_key(cfg["key_pair"])
    ssh_bin = ma_cluster_exec.pick_ssh_bin()

    # Phase 1: wait until 64/64 NPUs have no external workload
    t_wait_start = time.monotonic()
    polls = 0
    consecutive_ready = 0
    last_ext_busy = {}
    last_strict_idle = 0
    last_ready_npus = 0
    last_total_npus = 0

    while True:
        polls += 1
        snap = poll_workers_via_ssh(ssh_bin, entry, key_file, workers, timeout=45)
        all_ready, ready_npus, total_npus, ext_busy = analyze_poll(snap)
        last_ext_busy = ext_busy
        last_strict_idle = int(snap.get("idle_npus", 0)) if snap.get("ok") else 0
        last_ready_npus = ready_npus
        last_total_npus = total_npus

        if all_ready:
            consecutive_ready += 1
            if consecutive_ready >= stable_required:
                break
        else:
            consecutive_ready = 0

        elapsed = time.monotonic() - t_wait_start
        if elapsed >= max_wait_s:
            return fail({
                "stage": "wait_idle_timeout",
                "polls": polls,
                "wait_elapsed_s": round(elapsed, 1),
                "strict_idle": f"{last_strict_idle}/{last_total_npus}",
                "ready_without_external": f"{last_ready_npus}/{last_total_npus}",
                "external_busy": last_ext_busy,
            })
        time.sleep(poll_interval_s)

    wait_elapsed = round(time.monotonic() - t_wait_start, 2)

    # Phase 2: stop train.py placeholders once
    restore_mode = str(args.get("restore_train_mode", "auto"))
    had_train_before = last_strict_idle < 64
    stop_info = {"skipped": True, "had_train_before": had_train_before}
    if had_train_before:
        stop_res = run_all_workers(
            ssh_bin, entry, key_file, workers, STOP_TRAIN_SCRIPT,
            timeout=90, worker_timeout=60, out_limit=1200,
        )
        stop_info = {"all_ok": stop_res.get("all_ok"), "elapsed_s": stop_res.get("entry_elapsed_s"), "had_train_before": True}
        if not stop_res.get("all_ok"):
            run_all_workers(
                ssh_bin, entry, key_file, workers, restart_train_script,
                timeout=90, worker_timeout=60, out_limit=800,
            )
            return fail({
                "stage": "stop_train_failed",
                "wait_elapsed_s": wait_elapsed,
                "polls": polls,
                "workers": [
                    {"name": w["name"], "ok": w["ok"], "rc": w["rc"], "out": w.get("stdout", "")[-160:]}
                    for w in stop_res.get("workers", [])
                ],
            })

    # Phase 3: run cases back-to-back, restoring train.py in finally per restore_train_mode
    case_results = []
    restart_res = None
    aborted_busy = False
    should_restore = (restore_mode == "always") or (restore_mode == "auto" and had_train_before)
    default_verify = int(args.get("verify", 1))
    default_extra = list(args.get("extra_args") or [])
    try:
        for c in cases:
            cid = c["id"]
            subdir = c["subdir"]
            gmm_opt = int(c["gmm_opt"]) if c.get("gmm_opt") is not None else None
            domain = int(c["domain"])
            c_verify = int(c.get("verify", default_verify))
            c_extra = list(c.get("extra_args")) if c.get("extra_args") is not None else default_extra
            c_repo_dir = c.get("repo_dir") or repo_dir
            c_build_subdir = c.get("build_subdir") or build_subdir
            script = make_case_script(
                case_id=cid,
                subdir=subdir,
                gmm_opt=gmm_opt,
                domain=domain,
                repo_dir=c_repo_dir,
                build_subdir=c_build_subdir,
                out_base=out_base,
                master_addr=master_addr,
                master_port=master_port,
                job_id=job_id,
                run_root=run_root,
                verify=c_verify,
                extra_args=c_extra,
            )
            bres = run_all_workers(
                ssh_bin, entry, key_file, workers, script,
                timeout=360, worker_timeout=330, out_limit=10000,
            )
            item = {
                "id": cid,
                "subdir": subdir,
                "gmm_opt": gmm_opt,
                "domain": domain,
                "ok": bool(bres and bres.get("all_ok")),
                "elapsed_s": bres.get("entry_elapsed_s") if bres else None,
            }
            if item["ok"]:
                w0_out = ""
                for w in bres.get("workers", []):
                    if w["node_rank"] == 0:
                        w0_out = w.get("stdout", "")
                mlines = [ln for ln in w0_out.splitlines() if ln.startswith("__CASE_METRICS__")]
                if mlines:
                    item["metrics"] = json.loads(mlines[-1].removeprefix("__CASE_METRICS__"))
                else:
                    item["raw_tail"] = w0_out[-1200:]
            else:
                fails = [
                    {
                        "name": w["name"], "ok": w["ok"], "rc": w["rc"],
                        "out": w.get("stdout", "")[-300:], "err": w.get("stderr", "")[-300:],
                    }
                    for w in (bres.get("workers", []) if bres else [])
                    if not w.get("ok")
                ]
                item["workers_fail"] = fails
                if any(f.get("rc") == 2 for f in fails):
                    aborted_busy = True
            case_results.append(item)
            if aborted_busy:
                break
    finally:
        if should_restore:
            restart_res = run_all_workers(
                ssh_bin, entry, key_file, workers, restart_train_script,
                timeout=90, worker_timeout=60, out_limit=800,
            )

    # Phase 4: pull profiling for all passing cases in a single tar-over-SSH transfer
    passed_subdirs = [x["subdir"] for x in case_results if x["ok"]]
    pull_info = None
    if passed_subdirs:
        pull_info = pull_subdirs_untruncated(
            ssh_bin, entry, key_file, out_base, passed_subdirs, local_base_name
        )

    out_payload = {
        "ok": all(x["ok"] for x in case_results) and len(case_results) == len(cases),
        "aborted_external_busy": aborted_busy,
        "wait": {"polls": polls, "wait_elapsed_s": wait_elapsed, "stable_polls": stable_required},
        "stop_train": stop_info,
        "cases": case_results,
        "profile_pull": pull_info,
        "train_restored": {
            "all_ok": bool(restart_res and restart_res.get("all_ok")),
            "workers": [
                {"name": w["name"], "ok": w["ok"], "out": w.get("stdout", "").strip().splitlines()[-1] if w.get("stdout", "").strip() else ""}
                for w in (restart_res.get("workers", []) if restart_res else [])
            ],
        },
    }
    text = json.dumps(out_payload, ensure_ascii=False, indent=2)
    if len(text.encode("utf-8")) > 56000:
        text = json.dumps(out_payload, ensure_ascii=False, separators=(",", ":"))
    sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
