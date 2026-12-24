#!/usr/bin/env python3
"""Runs directly on worker-0 via `python3 -`:
1. Monitors all 16 workers until all are IDLE or running only train.py; kills train.py if present.
2. Runs 64P cross-chassis (front 32P ma-w0..3 + back 32P ma-w8..11) full5 --split32 1:
   - Run 1: --verify 1 --profile 0 --warmup 10 --iterations 30 (10 warmup + 20 timed non-profiled rounds)
   - Run 2: --verify 0 --profile 1 --warmup 10 --iterations 11 (10 warmup + 1 traced round, saves trace JSONs)
3. Always re-launches /home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py
   to keep the ModelArts job alive.
"""

import concurrent.futures
import datetime
import json
import os
import re
import subprocess
import time

REPO_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-dc32-fused"
BUILD_DIR = REPO_DIR + "/.build/pooled_full5"
TILEXR_LIB = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr-rx64p/lib64"
RUNS_ROOT = "/mnt/sfsturbo/tilexr/workspaces/admin/runs"
TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
TRAIN_PY = TRAIN_DIR + "/train.py"

ALL_WORKERS = [f"ma-w{i}" for i in range(16)]
# Front 64P's first 32P (ma-w0..3) + Back 64P's first 32P (ma-w8..11) = 64P cross-chassis
TARGET_NODES = [
    ("ma-w0", "10.129.111.86"),
    ("ma-w1", "10.129.111.26"),
    ("ma-w2", "10.129.109.119"),
    ("ma-w3", "10.129.111.34"),
    ("ma-w8", "10.129.110.35"),
    ("ma-w9", "10.129.111.111"),
    ("ma-w10", "10.129.108.192"),
    ("ma-w11", "10.129.111.151"),
]
MASTER_ADDR = "10.129.111.86"


def ssh_run(target, cmd, timeout=30):
    try:
        p = subprocess.run(
            ["ssh", "-n", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", target,
             "bash", "--noprofile", "--norc", "-c", cmd],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout,
        )
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "TIMEOUT"


def check_worker_npu(target):
    # Returns dict: {target, ok, pids: [{pid, is_train, cmd}]}
    py_one = (
        "python3 -c \""
        "import json,os,re,subprocess;"
        "out=subprocess.run(['npu-smi','info'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,timeout=10).stdout;"
        "in_p=False; pids=[];"
        "for ln in out.splitlines():"
        "  if 'Process id' in ln: in_p=True; continue;"
        "  if not in_p or not ln.startswith('|') or 'No running processes' in ln: continue;"
        "  m=re.match(r'^\\|\\s*\\d+\\s+\\d+\\s*\\|\\s*(\\d+)\\s*\\|', ln);"
        "  if m: pids.append(int(m.group(1)));"
        "res=[];"
        "for pid in sorted(set(pids)):"
        "  try: cmd=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace').strip();"
        "  except Exception: cmd='unknown';"
        "  res.append({'pid':pid,'is_train':('train.py' in cmd),'cmd':cmd[:140]});"
        "print('===NPU==='+json.dumps(res)+'===END===')"
        "\""
    )
    rc, out, err = ssh_run(target, py_one, timeout=20)
    if rc != 0 or "===NPU===" not in out:
        return {"target": target, "ok": False, "rc": rc, "err": (err or out)[-160:], "pids": []}
    seg = out.split("===NPU===", 1)[1].split("===END===", 1)[0]
    try:
        pids = json.loads(seg)
    except Exception as e:
        return {"target": target, "ok": False, "rc": -2, "err": str(e), "pids": []}
    return {"target": target, "ok": True, "pids": pids}


def check_all_16_workers():
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        return list(ex.map(check_worker_npu, ALL_WORKERS))


def wait_until_idle_or_train_only(max_wait_s=1500, poll_s=5):
    t0 = time.time()
    polls = 0
    while True:
        polls += 1
        snap = check_all_16_workers()
        non_train_busy = []
        train_workers = []
        failed_workers = []
        for s in snap:
            if not s["ok"]:
                failed_workers.append(s)
                continue
            for p in s["pids"]:
                if p["is_train"]:
                    if s["target"] not in train_workers:
                        train_workers.append(s["target"])
                else:
                    non_train_busy.append({"target": s["target"], "pid": p["pid"], "cmd": p["cmd"]})
        if not failed_workers and not non_train_busy:
            return {
                "ready": True,
                "polls": polls,
                "waited_s": round(time.time() - t0, 1),
                "train_workers": train_workers,
            }
        if time.time() - t0 >= max_wait_s:
            return {
                "ready": False,
                "polls": polls,
                "waited_s": round(time.time() - t0, 1),
                "non_train_busy": non_train_busy[:16],
                "failed_workers": failed_workers[:8],
            }
        time.sleep(poll_s)


def kill_train_on_workers(targets):
    if not targets:
        return
    cmd = "pkill -TERM -f 'synthetic-training-20261221T022447Z/train.py' 2>/dev/null || pkill -TERM -f 'train.py' 2>/dev/null || true"
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        list(ex.map(lambda t: ssh_run(t, cmd, timeout=15), targets))
    time.sleep(3)
    cmd_kill = "pkill -KILL -f 'synthetic-training-20261221T022447Z/train.py' 2>/dev/null || true"
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        list(ex.map(lambda t: ssh_run(t, cmd_kill, timeout=15), targets))
    time.sleep(2)


def cleanup_full5_on_targets():
    cmd = "pkill -KILL -f 'full5_distributed_host' 2>/dev/null || true"
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(lambda pair: ssh_run(pair[0], cmd, timeout=15), TARGET_NODES))


def relaunch_train_keepalive():
    # Launch train.py 0..7 3600 on worker-0 (and any other worker where train.py exists & NPUs idle)
    launch_cmd = rf'''
set -e
TRAIN_DIR="{TRAIN_DIR}"
if [ ! -f "$TRAIN_DIR/train.py" ]; then
    echo "===KA===NO_TRAIN_PY===END==="
    exit 0
fi
PYBIN=""
for cand in /home/ma-user/anaconda3/envs/*/bin/python3 /home/ma-user/anaconda3/bin/python3 /usr/local/python*/bin/python3 "$(which python3 2>/dev/null || true)"; do
    if [ -x "$cand" ] && "$cand" -c "import torch, torch_npu" >/dev/null 2>&1; then
        PYBIN="$cand"
        break
    fi
done
if [ -z "$PYBIN" ]; then
    echo "===KA===NO_TORCH_NPU_PYTHON===END==="
    exit 1
fi
source /usr/local/Ascend/cann/set_env.sh 2>/dev/null || true
cd "$TRAIN_DIR"
PIDS=""
for r in 0 1 2 3 4 5 6 7; do
    nohup "$PYBIN" "$TRAIN_DIR/train.py" "$r" 3600 </dev/null >"$TRAIN_DIR/rank${{r}}.log" 2>&1 &
    PIDS="$PIDS $!"
done
sleep 4
ALIVE=$(pgrep -fc "train.py" || echo 0)
echo "===KA===OK py=$PYBIN alive=$ALIVE pids=$PIDS===END==="
'''
    # Launch on worker-0 (where original startup.json / train.py lived)
    rc, out, err = ssh_run("ma-w0", launch_cmd, timeout=45)
    msg = out
    if "===KA===" in out:
        msg = out.split("===KA===", 1)[1].split("===END===", 1)[0]
    else:
        msg = (out + " " + err)[-300:]
    return {"worker": "ma-w0", "rc": rc, "status": msg.strip()}


def run_64p_phase(run_dir, phase_name, extra_args, master_port, domain, timeout_s=420):
    phase_log_dir = os.path.join(run_dir, phase_name)
    os.makedirs(phase_log_dir, exist_ok=True)
    # Refresh NFS cache on all 8 target nodes
    refresh_cmd = f"ls '{BUILD_DIR}' '{phase_log_dir}' >/dev/null 2>&1 || true"
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(lambda pair: ssh_run(pair[0], refresh_cmd, timeout=15), TARGET_NODES))

    def run_one_node(node_rank):
        target, ip = TARGET_NODES[node_rank]
        node_log_dir = os.path.join(phase_log_dir, f"node_{node_rank}_{target}")
        os.makedirs(node_log_dir, exist_ok=True)
        local_tmp = f"/tmp/tilexr/admin/dc32_{phase_name}_n{node_rank}"
        cmd = (
            f"set -euo pipefail; "
            f"source /usr/local/Ascend/cann/set_env.sh; "
            f"export LD_LIBRARY_PATH='{TILEXR_LIB}':\"${{LD_LIBRARY_PATH:-}}\"; "
            f"export PYTHONPYCACHEPREFIX='{local_tmp}/pycache'; "
            f"export ASCEND_PROCESS_LOG_PATH='{local_tmp}/plog'; "
            f"mkdir -p '{local_tmp}/pycache' '{local_tmp}/plog' '{node_log_dir}'; "
            f"python3 '{REPO_DIR}/tests/megamoe_pooled/run_full5_distributed.py' "
            f"--nnodes 8 --node-rank {node_rank} --local-ranks 8 "
            f"--master-addr {MASTER_ADDR} --master-port {master_port} --domain {domain} "
            f"--build-dir '{BUILD_DIR}' --log-dir '{node_log_dir}' "
            f"--tokens 1024 --local-experts 6 --topk 6 --shared 1 --hidden 5120 --intermediate 2304 "
            f"--split32 1 --nd 32 --nc 0 --nw 16 --ns 16 --ng 32 "
            f"--send-order out_fm_first --rank-cq 0 --shared-emit swiglu --intra-node urma "
            f"--clock-align 1 --clock-align-mode each --timeout 300 "
            f"{extra_args}"
        )
        t0 = time.time()
        rc, out, err = ssh_run(target, cmd, timeout=timeout_s)
        return {
            "node_rank": node_rank,
            "target": target,
            "ip": ip,
            "rc": rc,
            "elapsed_s": round(time.time() - t0, 1),
            "out_tail": out[-1200:],
            "err_tail": err[-600:],
            "log_dir": node_log_dir,
        }

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        node_results = list(ex.map(run_one_node, range(8)))

    # Collect key summary lines from node 0's rank_0.log (and any failing rank log)
    key_lines = []
    fail_excerpt = ""
    n0_dir = os.path.join(phase_log_dir, "node_0_ma-w0")
    for root, _, files in os.walk(n0_dir):
        if "rank_0.log" in files:
            txt = open(os.path.join(root, "rank_0.log"), errors="replace").read()
            for ln in txt.splitlines():
                if any(k in ln for k in (
                    "FULL5_CONFIG", "FULL5_VERIFY", "FULL5_BENCH", "FULL5_CLOCK",
                    "FULL5_PROFILE", "POOLED_FULL5_PASS", "TILEXR-PORTS",
                    "CLUSTER", "SUMMARY", "P50", "p50", "ERROR", "FATAL", "terminate", "Exception",
                )):
                    key_lines.append(ln)
            if not key_lines:
                key_lines = txt.splitlines()[-30:]
            break

    all_ok = all(r["rc"] == 0 for r in node_results)
    if not all_ok:
        for r in node_results:
            if r["rc"] != 0:
                # Find any rank log with error
                for root, _, files in os.walk(r["log_dir"]):
                    for fn in sorted(files):
                        if fn.startswith("rank_") and fn.endswith(".log"):
                            t = open(os.path.join(root, fn), errors="replace").read()
                            if "POOLED_FULL5_PASS" not in t:
                                fail_excerpt = f"{r['target']}/{fn}: " + t[-1000:]
                                break
                    if fail_excerpt:
                        break
                if fail_excerpt:
                    break

    return {
        "ok": all_ok,
        "phase_log_dir": phase_log_dir,
        "node_rcs": {r["target"]: r["rc"] for r in node_results},
        "elapsed_s": max(r["elapsed_s"] for r in node_results),
        "rank0_key_lines": key_lines[:80],
        "fail_excerpt": fail_excerpt,
        "node0_err": node_results[0]["err_tail"][-400:] if not all_ok else "",
    }


def main():
    t_start = time.time()
    tz8 = datetime.timezone(datetime.timedelta(hours=8))
    ts = datetime.datetime.now(tz8).strftime("%Y%m%d_%H%M%S")
    run_dir = os.path.join(RUNS_ROOT, f"{ts}_dc32_fused_64p")
    os.makedirs(run_dir, exist_ok=True)

    result = {
        "run_dir": run_dir,
        "target_nodes": [f"{t}({ip})" for t, ip in TARGET_NODES],
        "wait": None,
        "run1_bench": None,
        "run2_trace": None,
        "trace_files": [],
        "keepalive": None,
    }

    try:
        # Step 1: Wait until all 16 workers are IDLE or train.py only
        wait_info = wait_until_idle_or_train_only(max_wait_s=1500, poll_s=5)
        result["wait"] = wait_info
        if not wait_info["ready"]:
            result["status"] = "POLL_TIMEOUT"
            print("===BEGIN_RUN_RES===")
            print(json.dumps(result, ensure_ascii=False))
            print("===END_RUN_RES===")
            return

        if wait_info.get("train_workers"):
            kill_train_on_workers(wait_info["train_workers"])

        # Step 2: Run 1 — 10 warmup + 20 timed non-profiled rounds (+ verify 1)
        r1 = run_64p_phase(
            run_dir, "run1_bench_w10_i20",
            "--verify 1 --profile 0 --warmup 10 --iterations 30",
            master_port=29710, domain=0, timeout_s=420,
        )
        result["run1_bench"] = r1

        # Step 3: Run 2 — 10 warmup + 1 profiled trace round
        if r1["ok"]:
            prof_dir = os.path.join(run_dir, "profile")
            os.makedirs(prof_dir, exist_ok=True)
            r2 = run_64p_phase(
                run_dir, "run2_trace_w10_i1",
                f"--verify 0 --profile 1 --profile-dir '{prof_dir}' --warmup 10 --iterations 11",
                master_port=29730, domain=1, timeout_s=420,
            )
            result["run2_trace"] = r2

            # List generated profile/trace files and read cluster summary text if present
            tfiles = []
            prof_summary_text = ""
            for root, _, files in os.walk(prof_dir):
                for fn in sorted(files):
                    fp = os.path.join(root, fn)
                    sz = os.path.getsize(fp)
                    tfiles.append({"path": fp, "bytes": sz})
                    if fn.endswith((".txt", ".md")) or ("summary" in fn and fn.endswith(".json")):
                        if sz <= 32768 and len(prof_summary_text) < 12000:
                            prof_summary_text += f"\n--- {fn} ---\n" + open(fp, errors="replace").read()[:6000]
            result["trace_files"] = tfiles[:40]
            result["profile_summary_text"] = prof_summary_text[:12000]

        result["status"] = "PASS" if (r1["ok"] and result["run2_trace"] and result["run2_trace"]["ok"]) else "FAIL"
    finally:
        cleanup_full5_on_targets()
        result["keepalive"] = relaunch_train_keepalive()
        result["total_elapsed_s"] = round(time.time() - t_start, 1)

    print("===BEGIN_RUN_RES===")
    print(json.dumps(result, ensure_ascii=False))
    print("===END_RUN_RES===")


if __name__ == "__main__":
    main()
