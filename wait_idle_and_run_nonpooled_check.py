#!/usr/bin/env python3
"""Run non-pooled AIC/AIV MegaMoE (5b5fe53 / tests/test_mega_moe.py, 64P BS1024)
AND pooled ee0fb6c (same-cluster environment calibration) back-to-back on 4f641ec7 Supernode A,
always restoring train.py placeholders on worker-0..7 in finally."""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import subprocess
import sys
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


def run_all_workers(ssh_bin: str, entry: dict, key_file: Path, workers: list[dict], script: str,
                    timeout: int, worker_timeout: int, out_limit: int = 12000) -> dict:
    bash_b64 = base64.b64encode(script.encode("utf-8")).decode("ascii")
    py_src = (
        ma_cluster_exec.ALL_WORKERS_RUNNER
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


def poll_once(timeout: int = 45) -> dict:
    p = subprocess.run(
        [sys.executable, str(CHECKER_PATH), "--config", str(WORKER_INFO_PATH), "--json"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )
    if p.returncode != 0:
        return {"ok": False, "error": p.stderr.strip()[-400:] or f"rc={p.returncode}"}
    data = json.loads(p.stdout)
    data["ok"] = True
    return data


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

RESTART_TRAIN_SCRIPT = r'''set -euo pipefail
DIR=/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z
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
    nohup "$PY" "$DIR/train.py" "$d" 43200 </dev/null >>"$DIR/rank${d}.log" 2>&1 &
  done
  sleep 8
fi
PROC_CNT=$(pgrep -fc '[s]ynthetic-training-20261221T022447Z/train.py' || true)
NPU_CNT=$(npu-smi info | grep -c 'python3' || true)
echo "WORKER=$MA_WORKER_NAME TRAIN_PROCS=$PROC_CNT NPU_ACTIVE=$NPU_CNT"
test "$PROC_CNT" -eq 8
test "$NPU_CNT" -ge 8
'''


def make_nonpooled_script(repo_dir: str, samples_dir: str, master_addr: str, job_id: str) -> str:
    return f'''set -euo pipefail
IDLE_LINES=$(npu-smi info | grep -c 'No running processes found in NPU' || true)
if [ "$IDLE_LINES" -ne 8 ]; then
  echo "NOT_IDLE worker=$MA_WORKER_NAME idle=$IDLE_LINES"
  exit 2
fi
REPO={repo_dir}
SAMPLES_DIR={samples_dir}
TILEXR=/mnt/sfsturbo/tilexr/workspaces/c00996840/installs/tilexr-sdk
LOCAL_ROOT=/tmp/tilexr/hapi-hzy/ma-job-{job_id}
PY=/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3
mkdir -p "$LOCAL_ROOT/dg_jit_cache" "$LOCAL_ROOT/pycache" "$LOCAL_ROOT/plog_nonpooled" "$SAMPLES_DIR"
export DG_JIT_CACHE_DIR="$LOCAL_ROOT/dg_jit_cache"
export PYTHONPYCACHEPREFIX="$LOCAL_ROOT/pycache"
export ASCEND_PROCESS_LOG_PATH="$LOCAL_ROOT/plog_nonpooled"
export PYTHONPATH="$REPO:$REPO/tests"
export MASTER_ADDR={master_addr}
export MASTER_PORT=29800
export WORLD_SIZE=8
export RANK="$MA_NODE_RANK"
set +u
source /usr/local/Ascend/cann-9.2.2/set_env.sh
set -u
cd "$REPO"
"$PY" tests/test_mega_moe.py \\
  --comm-backend tilexr \\
  --tilexr-install "$TILEXR" \\
  --tilexr-domain 40 \\
  --tilexr-rounds 3 \\
  --op-mode full \\
  --low-latency 1 \\
  --combine-policy urma-v0 \\
  --urma-ports auto \\
  --num-processes 8 \\
  --hidden 5120 --intermediate-hidden 2304 \\
  --num-experts 384 --num-topk 6 --num-tokens 1024 --num-shared-experts 1 \\
  --routing balanced \\
  --clock-align 1 \\
  --measure-timer \\
  --samples-dir "$SAMPLES_DIR" > /tmp/nonpooled_n${{MA_NODE_RANK}}.log 2>&1 || {{
    echo "=== FAIL NODE ${{MA_NODE_RANK}} ==="
    tail -n 60 /tmp/nonpooled_n${{MA_NODE_RANK}}.log || true
    exit 1
  }}
echo "NONPOOLED_NODE_${{MA_NODE_RANK}}_PASS"
'''


def make_ee0fb6c_calib_script(repo_dir: str, master_addr: str, job_id: str) -> str:
    return f'''set -euo pipefail
IDLE_LINES=$(npu-smi info | grep -c 'No running processes found in NPU' || true)
if [ "$IDLE_LINES" -ne 8 ]; then
  echo "NOT_IDLE worker=$MA_WORKER_NAME idle=$IDLE_LINES"
  exit 2
fi
REPO={repo_dir}
BUILD_DIR="$REPO/.build/pooled_full5"
LOCAL_ROOT=/tmp/tilexr/hapi-hzy/ma-job-{job_id}
mkdir -p "$LOCAL_ROOT/pycache" "$LOCAL_ROOT/jit_cache" "$LOCAL_ROOT/plog_ee_calib" \\
  "$LOCAL_ROOT/runtime_logs/ee_calib_cold" "$LOCAL_ROOT/runtime_logs/ee_calib_warm"
export PYTHONPYCACHEPREFIX="$LOCAL_ROOT/pycache"
export ASCEND_CACHE_PATH="$LOCAL_ROOT/jit_cache"
export ASCEND_PROCESS_LOG_PATH="$LOCAL_ROOT/plog_ee_calib"
set +u
source /usr/local/Ascend/cann-9.2.2/set_env.sh
set -u
ls "$BUILD_DIR" >/dev/null
cd "$REPO"

python3 tests/megamoe_pooled/run_full5_distributed.py \\
  --nnodes 8 --node-rank "$MA_NODE_RANK" --local-ranks 8 \\
  --master-addr {master_addr} --master-port 29700 --domain 61 \\
  --build-dir "$BUILD_DIR" --log-dir "$LOCAL_ROOT/runtime_logs/ee_calib_cold" \\
  --tokens 1024 --local-experts 6 --topk 6 --shared 1 \\
  --verify 0 --warmup 5 --iterations 25 --clock-align 1 --cold-l2 1 --timeout 180 >/tmp/ee_calib_cold_n${{MA_NODE_RANK}}.out

python3 tests/megamoe_pooled/run_full5_distributed.py \\
  --nnodes 8 --node-rank "$MA_NODE_RANK" --local-ranks 8 \\
  --master-addr {master_addr} --master-port 29700 --domain 62 \\
  --build-dir "$BUILD_DIR" --log-dir "$LOCAL_ROOT/runtime_logs/ee_calib_warm" \\
  --tokens 1024 --local-experts 6 --topk 6 --shared 1 \\
  --verify 0 --warmup 5 --iterations 25 --clock-align 1 --cold-l2 0 --timeout 180 >/tmp/ee_calib_warm_n${{MA_NODE_RANK}}.out

if [ "$MA_NODE_RANK" -eq 0 ]; then
  D_COLD=$(ls -1dt "$LOCAL_ROOT/runtime_logs/ee_calib_cold"/full5-node0-* | head -n 1)
  D_WARM=$(ls -1dt "$LOCAL_ROOT/runtime_logs/ee_calib_warm"/full5-node0-* | head -n 1)
  echo '=== EE0FB6C CALIB COLD-L2 ==='
  grep -E '^(FULL5_CONFIG|FULL5_BENCH_SUMMARY|POOLED_FULL5_)' "$D_COLD/rank_0.log" || true
  echo '=== EE0FB6C CALIB WARM-L2 ==='
  grep -E '^(FULL5_CONFIG|FULL5_BENCH_SUMMARY|POOLED_FULL5_)' "$D_WARM/rank_0.log" || true
else
  echo "EE_CALIB_NODE_${{MA_NODE_RANK}}_PASS"
fi
'''


def summarize_nonpooled_on_worker0(ssh_bin: str, entry: dict, key_file: Path,
                                   repo_dir: str, samples_dir: str) -> dict:
    py_code = (
        "import json, pathlib, statistics, sys\n"
        f"sys.path.insert(0, {repo_dir!r} + '/tests')\n"
        "from megamoe_tilexr_measure import summarize_rank_samples\n"
        f"sdir = pathlib.Path({samples_dir!r})\n"
        "records = {}\n"
        "meta = {}\n"
        "for r in range(64):\n"
        "    fp = sdir / f'rank{r:04d}_tilexr_dispatch.json'\n"
        "    if not fp.is_file():\n"
        "        continue\n"
        "    arr = json.loads(fp.read_text())\n"
        "    row = arr[0]\n"
        "    records[r] = row['measurement']\n"
        "    if r == 0:\n"
        "        meta = {k: row.get(k) for k in ('world_size','tokens_per_rank','op_mode','dispatch','combine','mte_combine_reference','finite_output','repeated_output','expert_counts','clock_align','transport_info')}\n"
        "if len(records) != 64:\n"
        "    print('__NP_SUM__' + json.dumps({'ok': False, 'found_ranks': len(records), 'meta': meta}))\n"
        "else:\n"
        "    s = summarize_rank_samples(records, 64)\n"
        "    slowest_vals = [x['max_us'] for x in s['iterations']]\n"
        "    all_vals = [row['duration_us'] for r in range(64) for row in records[r]['samples']]\n"
        "    out = {\n"
        "        'ok': True,\n"
        "        'meta': meta,\n"
        "        'warmups': s['warmups'],\n"
        "        'measured': s['measured'],\n"
        "        'slowest_mean_us': round(statistics.fmean(slowest_vals), 2),\n"
        "        'slowest_p50_us': round(s['slowest_rank_us']['p50'], 2),\n"
        "        'slowest_p95_us': round(s['slowest_rank_us']['p95'], 2),\n"
        "        'slowest_min_us': round(s['slowest_rank_us']['min'], 2),\n"
        "        'slowest_max_us': round(s['slowest_rank_us']['max'], 2),\n"
        "        'all_ranks_mean_us': round(statistics.fmean(all_vals), 2),\n"
        "        'all_ranks_p50_us': round(s['all_rank_duration_us']['p50'], 2),\n"
        "        'all_ranks_p95_us': round(s['all_rank_duration_us']['p95'], 2),\n"
        "        'rank_range_p50_us': round(s['rank_range_us']['p50'], 2),\n"
        "        'rank_range_p95_us': round(s['rank_range_us']['p95'], 2),\n"
        "    }\n"
        "    print('__NP_SUM__' + json.dumps(out, ensure_ascii=False))\n"
    )
    b64 = base64.b64encode(py_code.encode("utf-8")).decode("ascii")
    cmd = f"python3 -c \"import base64; exec(base64.b64decode('{b64}').decode('utf-8'))\""
    res = ma_cluster_exec.run_entry_ssh(ssh_bin, entry, key_file, cmd, timeout=45)
    lines = [ln for ln in res["stdout"].splitlines() if ln.startswith("__NP_SUM__")]
    if not lines:
        return {"ok": False, "rc": res["rc"], "stderr": res["stderr"][-400:]}
    return json.loads(lines[-1].removeprefix("__NP_SUM__"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))

    repo_dir = args["repo_dir"]
    samples_dir = args["samples_dir"]
    run_calib = bool(args.get("run_calib", False))
    domain_id = int(args.get("domain_id", 40))
    max_wait_s = int(args.get("max_wait_seconds", 600))
    poll_interval_s = int(args.get("poll_interval_seconds", 5))
    stable_required = int(args.get("stable_polls", 2))

    cfg = json.loads(WORKER_INFO_PATH.read_text(encoding="utf-8-sig"))
    job_id = cfg["job_id"]
    entry = cfg["entry"]
    workers = cfg["workers"]
    master_addr = workers[0]["ip"]
    key_file = ma_cluster_exec.locate_key(cfg["key_pair"])
    ssh_bin = ma_cluster_exec.pick_ssh_bin()

    # Wait for 64/64 NPUs free of external workloads
    t0 = time.monotonic()
    polls = 0
    consec = 0
    last_strict_idle = 0
    last_ext = {}
    while True:
        polls += 1
        snap = poll_once(timeout=45)
        ok, ready_npus, total_npus, ext = analyze_poll(snap)
        last_ext = ext
        last_strict_idle = int(snap.get("idle_npus", 0)) if snap.get("ok") else 0
        if ok:
            consec += 1
            if consec >= stable_required:
                break
        else:
            consec = 0
        if time.monotonic() - t0 >= max_wait_s:
            return fail({"stage": "wait_idle_timeout", "polls": polls, "external_busy": last_ext})
        time.sleep(poll_interval_s)
    wait_elapsed = round(time.monotonic() - t0, 2)

    stop_info = {"skipped": True}
    if last_strict_idle < 64:
        stop_res = run_all_workers(ssh_bin, entry, key_file, workers, STOP_TRAIN_SCRIPT, timeout=90, worker_timeout=60, out_limit=1000)
        stop_info = {"all_ok": stop_res.get("all_ok"), "elapsed_s": stop_res.get("entry_elapsed_s")}
        if not stop_res.get("all_ok"):
            run_all_workers(ssh_bin, entry, key_file, workers, RESTART_TRAIN_SCRIPT, timeout=90, worker_timeout=60, out_limit=800)
            return fail({"stage": "stop_train_failed", "workers": [{"name": w["name"], "ok": w["ok"], "out": w.get("stdout", "")[-160:]} for w in stop_res.get("workers", [])]})

    nonpooled_res = None
    calib_res = None
    restart_res = None
    try:
        np_script = make_nonpooled_script(repo_dir, samples_dir, master_addr, job_id).replace("--tilexr-domain 40", f"--tilexr-domain {domain_id}")
        nonpooled_res = run_all_workers(ssh_bin, entry, key_file, workers, np_script, timeout=480, worker_timeout=450, out_limit=8000)

        if run_calib:
            cal_script = make_ee0fb6c_calib_script(repo_dir, master_addr, job_id)
            calib_res = run_all_workers(ssh_bin, entry, key_file, workers, cal_script, timeout=240, worker_timeout=210, out_limit=8000)
    finally:
        restart_res = run_all_workers(ssh_bin, entry, key_file, workers, RESTART_TRAIN_SCRIPT, timeout=90, worker_timeout=60, out_limit=800)

    np_summary = None
    if nonpooled_res and nonpooled_res.get("all_ok"):
        np_summary = summarize_nonpooled_on_worker0(ssh_bin, entry, key_file, repo_dir, samples_dir)

    calib_w0 = ""
    if calib_res and calib_res.get("all_ok"):
        for w in calib_res.get("workers", []):
            if w["node_rank"] == 0:
                calib_w0 = w.get("stdout", "")

    out = {
        "ok": bool(nonpooled_res and nonpooled_res.get("all_ok")),
        "wait": {"polls": polls, "wait_elapsed_s": wait_elapsed},
        "stop_train": stop_info,
        "nonpooled": {
            "ok": bool(nonpooled_res and nonpooled_res.get("all_ok")),
            "elapsed_s": nonpooled_res.get("entry_elapsed_s") if nonpooled_res else None,
            "summary": np_summary,
            "fail_workers": [
                {"name": w["name"], "rc": w["rc"], "out": w.get("stdout", "")[-600:], "err": w.get("stderr", "")[-400:]}
                for w in (nonpooled_res.get("workers", []) if nonpooled_res else []) if not w.get("ok")
            ],
        },
        "ee0fb6c_calib": {
            "ok": bool(calib_res and calib_res.get("all_ok")),
            "elapsed_s": calib_res.get("entry_elapsed_s") if calib_res else None,
            "rank0_output": calib_w0,
        },
        "train_restored": {
            "all_ok": bool(restart_res and restart_res.get("all_ok")),
            "workers": [
                {"name": w["name"], "ok": w["ok"], "out": w.get("stdout", "").strip().splitlines()[-1] if w.get("stdout", "").strip() else ""}
                for w in (restart_res.get("workers", []) if restart_res else [])
            ],
        },
    }
    sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
