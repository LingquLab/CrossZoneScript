import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")
USER = "d00943142"
REPO = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/DeepGEMM-Ascend-5121114"
RUN_ROOT = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/20261222_092028_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923"
LOCAL_TMP = f"/tmp/tilexr/{USER}/ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923"
TX = "/mnt/sfsturbo/tilexr/workspaces/c00996840/installs/tilexr-sdk"
CANN_ENV = "/usr/local/Ascend/cann-9.2.2/set_env.sh"
MASTER_IP = "10.129.108.192"

def run_ma(args, timeout=260):
    p = subprocess.run([sys.executable, MA] + args, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr

def exec_all(cmd, timeout=240):
    rc, out, err = run_ma(["exec", "--input", JOB, "--timeout", str(timeout), "--json", "--cmd", cmd], timeout=timeout + 30)
    try:
        return rc, json.loads(out), err
    except Exception:
        return rc, {"raw_out": out[-2000:], "raw_err": err[-1000:]}, err

def exec_w0(cmd, timeout=60):
    rc, out, err = run_ma(["exec", "--input", JOB, "--workers", "worker-0", "--timeout", str(timeout), "--json", "--cmd", cmd], timeout=timeout + 20)
    try:
        j = json.loads(out)
        w0 = j["workers"][0] if j.get("workers") else {}
        return w0.get("exit_code", rc), w0.get("stdout", ""), w0.get("stderr", "")
    except Exception:
        return rc, out[-2000:], err[-1000:]

NODE_RANK_SNIPPET = """
IPS=$(ip -4 -o addr show | awk '{print $4}' | cut -d/ -f1 | tr '\n' ' ')
NODE_RANK=-1
case " $IPS " in
  *" 10.129.108.192 "*) NODE_RANK=0 ;;
  *" 10.129.107.164 "*) NODE_RANK=1 ;;
  *" 10.129.111.95 "*)  NODE_RANK=2 ;;
  *" 10.129.111.111 "*) NODE_RANK=3 ;;
  *" 10.129.111.151 "*) NODE_RANK=4 ;;
  *" 10.129.110.35 "*)  NODE_RANK=5 ;;
  *" 10.129.104.41 "*)  NODE_RANK=6 ;;
  *" 10.129.107.34 "*)  NODE_RANK=7 ;;
esac
if [ "$NODE_RANK" -lt 0 ]; then echo "UNKNOWN_NODE_IP"; exit 2; fi
"""

CASES = [
    {"name": "08_ep64_bs1024_L6_F1_16W16D16S16C_opt23", "F": 1, "nw": 16, "nd": 16, "ns": 16, "nc": 16, "opt": 23, "dom": 10},
    {"name": "09_ep64_bs1024_L6_F1_12W16D8S28C_opt23",  "F": 1, "nw": 12, "nd": 16, "ns": 8,  "nc": 28, "opt": 23, "dom": 11},
    {"name": "10_ep64_bs1024_L6_F0_16W16D16S16C_opt23", "F": 0, "nw": 16, "nd": 16, "ns": 16, "nc": 16, "opt": 23, "dom": 12},
    {"name": "11_ep64_bs1024_L6_F0_12W16D8S28C_opt23",  "F": 0, "nw": 12, "nd": 16, "ns": 8,  "nc": 28, "opt": 23, "dom": 13},
]

report = {"stopped_keepalive": None, "idle_verified": False, "cases": [], "restarted_keepalive": None}

try:
    # 1. Stop keep-alive train.py across all 8 workers and refresh NFS cache
    stop_cmd = (
        f"set +e; ls -la {REPO}/.build/pooled_full5 >/dev/null 2>&1; "
        "pkill -f 'synthetic-training-20261221T022447Z/train.py' 2>/dev/null || true; "
        "sleep 2; "
        "pkill -9 -f 'synthetic-training-20261221T022447Z/train.py' 2>/dev/null || true; "
        "echo STOPPED"
    )
    rc, j, _ = exec_all(stop_cmd, timeout=45)
    report["stopped_keepalive"] = {"rc": rc, "all_ok": j.get("all_ok")}

    # 2. Verify 64/64 NPUs idle across all 8 workers
    idle_cmd = (
        "set +e; "
        "out=$(npu-smi info 2>/dev/null | awk '/Process id/{flag=1;next} flag{print}'); "
        "if echo \"$out\" | grep -q 'No running processes'; then echo IDLE; "
        "else echo BUSY=$(echo \"$out\" | grep -E '^\\|[[:space:]]*[0-9]' | wc -l); fi"
    )
    for attempt in range(4):
        rc, j, _ = exec_all(idle_cmd, timeout=45)
        states = {w["name"]: w.get("stdout", "").strip() for w in j.get("workers", [])}
        report["idle_states"] = states
        if len(states) == 8 and all(v == "IDLE" for v in states.values()):
            report["idle_verified"] = True
            break
        time.sleep(3)

    if not report["idle_verified"]:
        raise RuntimeError(f"64 NPUs not idle after stopping train.py: {report.get('idle_states')}")

    # 3. Execute all 4 64P cases sequentially
    for c in CASES:
        cname = c["name"]
        pdir = f"{RUN_ROOT}/summary/{cname}"
        run_cmd = f"""set -eo pipefail
{NODE_RANK_SNIPPET}
source {CANN_ENV}
export TILEXR_PREFIX={TX}
export LD_LIBRARY_PATH="$TILEXR_PREFIX/lib64:$ASCEND_HOME_PATH/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${{LD_LIBRARY_PATH:-}}"
export PYTHONPYCACHEPREFIX={LOCAL_TMP}/pycache
export ASCEND_CACHE_PATH={LOCAL_TMP}/jit_cache
mkdir -p "{LOCAL_TMP}/pycache" "{LOCAL_TMP}/jit_cache" "{RUN_ROOT}/nodes/worker-$NODE_RANK/logs/{cname}" "{pdir}"
cd {REPO}
python3 tests/megamoe_pooled/run_full5_distributed.py \
  --nnodes 8 --node-rank "$NODE_RANK" --local-ranks 8 \
  --master-addr {MASTER_IP} --master-port 29700 --domain {c['dom']} \
  --tokens 1024 --local-experts 6 --shared {c['F']} \
  --nw {c['nw']} --nd {c['nd']} --ns {c['ns']} --nc {c['nc']} \
  --verify 1 --warmup 2 --iterations 5 --cold-l2 1 --profile 1 --gmm-opt {c['opt']} \
  --log-dir "{RUN_ROOT}/nodes/worker-$NODE_RANK/logs/{cname}" \
  --profile-dir "{pdir}" --timeout 180
"""
        t0 = time.time()
        rc, j, _ = exec_all(run_cmd, timeout=220)
        elapsed = round(time.time() - t0, 1)
        w_rcs = {w["name"]: w.get("exit_code") for w in j.get("workers", [])}
        w0_out = ""
        w0_err = ""
        for w in j.get("workers", []):
            if w["name"] == "worker-0":
                w0_out = w.get("stdout", "")[-1500:]
                w0_err = w.get("stderr", "")[-800:]

        # Summarize 64-rank profile_cluster_summary.json on worker-0
        sum_cmd = f"""python3 -c '
import json, statistics, glob, os
pdir = "{pdir}"
sf = os.path.join(pdir, "profile_cluster_summary.json")
out = {{"files": sorted(os.path.basename(x) for x in glob.glob(pdir + "/*"))}}
if os.path.isfile(sf):
    ranks = json.load(open(sf))["ranks"]
    keys = ["total_wall_us","d_end_us","w_end_us","g_end_us","g_busy_mean_us","g_aic_util_pct",
            "g_act_wait_mean_us","s_end_us","s_active_mean_us","s_util_pct","c_end_us",
            "c_data_done_us","c_notify_done_us","c_reduce_done_us","gap_g_to_c_data_us","gap_c_reduce_us"]
    out["n_ranks"] = len(ranks)
    out["mean"] = {{k: round(statistics.mean(r[k] for r in ranks), 2) for k in keys if k in ranks[0]}}
    out["max"]  = {{k: round(max(r[k] for r in ranks), 2) for k in ["total_wall_us","d_end_us","g_end_us","s_end_us","c_end_us"] if k in ranks[0]}}
print(json.dumps(out))
'"""
        _, s_out, _ = exec_w0(sum_cmd, timeout=45)
        try:
            prof_sum = json.loads(s_out.strip().splitlines()[-1])
        except Exception:
            prof_sum = {"raw": s_out[-800:]}

        report["cases"].append({
            "name": cname,
            "elapsed_s": elapsed,
            "all_ok": j.get("all_ok"),
            "worker_rcs": w_rcs,
            "profile_summary": prof_sum,
            "w0_tail": w0_out[-900:],
            "w0_err_tail": w0_err[-400:] if not j.get("all_ok") else "",
        })
        time.sleep(2)
finally:
    # 4. ALWAYS restart keep-alive train.py across all 8 workers!
    restart_cmd = (
        "set +e; "
        "cd /home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z 2>/dev/null || exit 0; "
        "for d in 0 1 2 3 4 5 6 7; do "
        "  nohup /home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3 "
        "  /home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py $d 43200 "
        "  >> /home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/rank${d}.log 2>&1 < /dev/null & "
        "done; "
        "sleep 1; pgrep -fc 'synthetic-training-20261221T022447Z/train.py'"
    )
    rc, j, _ = exec_all(restart_cmd, timeout=45)
    report["restarted_keepalive"] = {
        "rc": rc,
        "all_ok": j.get("all_ok"),
        "procs": {w["name"]: w.get("stdout", "").strip() for w in j.get("workers", [])},
    }

print(json.dumps(report, ensure_ascii=False))
