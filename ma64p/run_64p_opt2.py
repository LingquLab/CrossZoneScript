import base64
import json
import os
import subprocess
import sys
import tarfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")
PATCH = os.path.join(HERE, "our_opt2.patch")
USER = "d00943142"
SRC_REPO = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/DeepGEMM-Ascend-5121114"
DST_REPO = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/DeepGEMM-Ascend-opt2"
RUN_ROOT = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/20261222_092028_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923"
LOCAL_TMP = f"/tmp/tilexr/{USER}/ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923"
TX = "/mnt/sfsturbo/tilexr/workspaces/c00996840/installs/tilexr-sdk"
CANN_ENV = "/usr/local/Ascend/cann-9.2.2/set_env.sh"
MASTER_IP = "10.129.108.192"
DST_GREEN = r"D:\project\moegaMoePod\测试结果\优化记录"

def run_ma(args, timeout=330):
    p = subprocess.run([sys.executable, MA] + args, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr

def exec_all(cmd, timeout=240):
    rc, out, err = run_ma(["exec", "--input", JOB, "--timeout", str(timeout), "--json", "--cmd", cmd.strip()], timeout=timeout + 30)
    try:
        return rc, json.loads(out), err
    except Exception:
        return rc, {"raw_out": out[-2000:], "raw_err": err[-1000:]}, err

def exec_w0(cmd, timeout=300):
    rc, out, err = run_ma(["exec", "--input", JOB, "--workers", "worker-0", "--timeout", str(timeout), "--json", "--cmd", cmd.strip()], timeout=timeout + 30)
    try:
        j = json.loads(out)
        w0 = j["workers"][0] if j.get("workers") else {}
        return w0.get("exit_code", rc), w0.get("stdout", ""), w0.get("stderr", "")
    except Exception:
        return rc, out[-2000:], err[-1000:]

patch_b64 = base64.b64encode(open(PATCH, "rb").read()).decode("ascii")
report = {"build": None, "idle_verified": False, "cases": [], "restarted_keepalive": None, "bubble_compare": None, "archived": None}

# 1. Patch & CPU-build on worker-0 (zero NPU touch)
build_cmd = f"""set -eo pipefail
TMP_REPO="{DST_REPO}.staging.$$"
LOCAL_BUILD="{LOCAL_TMP}/build/pooled_full5_opt2"
rm -rf "$TMP_REPO" "$LOCAL_BUILD"
mkdir -p "$TMP_REPO" "$LOCAL_BUILD"
tar -cf - --exclude='.git' --exclude='.build' --exclude='build' -C "{SRC_REPO}" . | tar -xf - -C "$TMP_REPO"
python3 -c 'import base64, sys; open(sys.argv[1], "wb").write(base64.b64decode(sys.argv[2]))' "$TMP_REPO/our_opt2.patch" "{patch_b64}"
(cd "$TMP_REPO" && patch -p1 --batch < our_opt2.patch && rm -f our_opt2.patch)
rm -rf "{DST_REPO}.old"
if [ -d "{DST_REPO}" ]; then mv "{DST_REPO}" "{DST_REPO}.old"; fi
mv "$TMP_REPO" "{DST_REPO}"
rm -rf "{DST_REPO}.old"

source {CANN_ENV}
export TILEXR_PREFIX={TX}
export LD_LIBRARY_PATH="$TILEXR_PREFIX/lib64:$ASCEND_HOME_PATH/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${{LD_LIBRARY_PATH:-}}"
cd "{DST_REPO}"
bash tests/megamoe_pooled/run_full5_distributed.sh build "$LOCAL_BUILD"

mkdir -p "{DST_REPO}/.build/pooled_full5"
for f in full5_distributed.o full5_distributed_profiled.o full5_distributed_host; do
  cp "$LOCAL_BUILD/$f" "{DST_REPO}/.build/pooled_full5/$f.tmp.$$"
  mv -f "{DST_REPO}/.build/pooled_full5/$f.tmp.$$" "{DST_REPO}/.build/pooled_full5/$f"
done
echo "BUILD_OPT2_OK"
"""
b_rc, b_out, b_err = exec_w0(build_cmd, timeout=300)
report["build"] = {"rc": b_rc, "ok": ("BUILD_OPT2_OK" in b_out), "tail": b_out[-1200:], "err": b_err[-600:] if "BUILD_OPT2_OK" not in b_out else ""}
if "BUILD_OPT2_OK" not in b_out:
    print(json.dumps(report, ensure_ascii=False))
    sys.exit(0)

NODE_RANK_SNIPPET = """IPS=$(ip -4 -o addr show | awk '{print $4}' | cut -d/ -f1 | tr '\\n' ' ')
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
if [ "$NODE_RANK" -lt 0 ]; then echo "UNKNOWN_NODE_IP"; exit 2; fi"""

CASES = [
    ("12_ep64_bs1024_L6_F1_16W16D16S16C_opt23_midfix_batch", "12_20261222_full5-opt23-midfix-batch_ep64_bs1024_L6_F1_32G16W16D16S16C", 1, 20),
    ("13_ep64_bs1024_L6_F0_16W16D16S16C_opt23_midfix_batch", "13_20261222_full5-opt23-midfix-batch_ep64_bs1024_L6_F0_32G16W16D16S16C", 0, 21),
]

try:
    # 2. Stop keep-alive train.py across all 8 workers and refresh NFS cache
    stop_cmd = (
        f"set +e; ls -la {DST_REPO}/.build/pooled_full5 >/dev/null 2>&1; "
        "pkill -f 'synthetic-training-20261221T022447Z/train.py' 2>/dev/null || true; "
        "sleep 2; "
        "pkill -9 -f 'synthetic-training-20261221T022447Z/train.py' 2>/dev/null || true; "
        "echo STOPPED"
    )
    exec_all(stop_cmd, timeout=45)

    idle_cmd = (
        "set +e; "
        "out=$(npu-smi info 2>/dev/null | awk '/Process id/{flag=1;next} flag{print}'); "
        "if echo \"$out\" | grep -q 'No running processes'; then echo IDLE; "
        "else echo BUSY=$(echo \"$out\" | grep -E '^\\|[[:space:]]*[0-9]' | wc -l); fi"
    )
    for _ in range(4):
        _, j, _ = exec_all(idle_cmd, timeout=45)
        states = {w["name"]: w.get("stdout", "").strip() for w in j.get("workers", [])}
        report["idle_states"] = states
        if len(states) == 8 and all(v == "IDLE" for v in states.values()):
            report["idle_verified"] = True
            break
        time.sleep(3)

    if not report["idle_verified"]:
        raise RuntimeError(f"NPUs not idle: {report.get('idle_states')}")

    # 3. Run 12 (F=1) and 13 (F=0) with default 16W+16D+16S+16C and --gmm-opt 23
    for cname, _, F_val, dom in CASES:
        pdir = f"{RUN_ROOT}/summary/{cname}"
        run_cmd = f"""set -eo pipefail
{NODE_RANK_SNIPPET}
source {CANN_ENV}
export TILEXR_PREFIX={TX}
export LD_LIBRARY_PATH="$TILEXR_PREFIX/lib64:$ASCEND_HOME_PATH/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${{LD_LIBRARY_PATH:-}}"
export PYTHONPYCACHEPREFIX={LOCAL_TMP}/pycache
export ASCEND_CACHE_PATH={LOCAL_TMP}/jit_cache
mkdir -p "{LOCAL_TMP}/pycache" "{LOCAL_TMP}/jit_cache" "{RUN_ROOT}/nodes/worker-$NODE_RANK/logs/{cname}" "{pdir}"
cd {DST_REPO}
python3 tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank "$NODE_RANK" --local-ranks 8 --master-addr {MASTER_IP} --master-port 29700 --domain {dom} --tokens 1024 --local-experts 6 --shared {F_val} --nw 16 --nd 16 --ns 16 --nc 16 --verify 1 --warmup 2 --iterations 5 --cold-l2 1 --profile 1 --gmm-opt 23 --log-dir "{RUN_ROOT}/nodes/worker-$NODE_RANK/logs/{cname}" --profile-dir "{pdir}" --timeout 180"""
        t0 = time.time()
        _, j, _ = exec_all(run_cmd, timeout=220)
        elapsed = round(time.time() - t0, 1)
        w0_out = ""
        for w in j.get("workers", []):
            if w["name"] == "worker-0":
                w0_out = w.get("stdout", "")[-1200:]
        sum_cmd = f"""python3 -c '
import json, statistics, glob, os
pdir = "{pdir}"
sf = os.path.join(pdir, "profile_cluster_summary.json")
out = {{"files": sorted(os.path.basename(x) for x in glob.glob(pdir + "/*"))}}
if os.path.isfile(sf):
    ranks = json.load(open(sf))["ranks"]
    keys = ["total_wall_us","d_end_us","w_end_us","g_end_us","g_busy_mean_us","g_aic_util_pct",
            "g_act_wait_mean_us","s_end_us","s_active_mean_us","s_util_pct","c_end_us",
            "c_data_done_us","c_reduce_done_us","gap_g_to_c_data_us","gap_c_reduce_us"]
    out["n_ranks"] = len(ranks)
    out["mean"] = {{k: round(statistics.mean(r[k] for r in ranks), 2) for k in keys if k in ranks[0]}}
    out["max"]  = {{k: round(max(r[k] for r in ranks), 2) for k in ["total_wall_us","g_end_us","s_end_us","c_end_us"] if k in ranks[0]}}
print(json.dumps(out))
'"""
        _, s_out, _ = exec_w0(sum_cmd, timeout=45)
        try:
            prof_sum = json.loads(s_out.strip().splitlines()[-1])
        except Exception:
            prof_sum = {"raw": s_out[-600:]}
        report["cases"].append({"name": cname, "elapsed_s": elapsed, "profile_summary": prof_sum, "w0_tail": w0_out[-800:]})
        time.sleep(2)
finally:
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
    _, j, _ = exec_all(restart_cmd, timeout=45)
    report["restarted_keepalive"] = {w["name"]: w.get("stdout", "").strip() for w in j.get("workers", [])}

# 4. Compare bubbles (08 vs 12, 10 vs 13) AND pack 12+13 traces on worker-0
cmp_and_pack = f"""python3 - <<'RPY'
import json, statistics, os, tarfile

root = "{RUN_ROOT}/summary"
pairs = [
    ("08_F1_before", f"{{root}}/08_ep64_bs1024_L6_F1_16W16D16S16C_opt23/chrome_trace_rank0_rank0.json"),
    ("12_F1_after",  f"{{root}}/12_ep64_bs1024_L6_F1_16W16D16S16C_opt23_midfix_batch/chrome_trace_rank0_rank0.json"),
    ("10_F0_before", f"{{root}}/10_ep64_bs1024_L6_F0_16W16D16S16C_opt23/chrome_trace_rank0_rank0.json"),
    ("13_F0_after",  f"{{root}}/13_ep64_bs1024_L6_F0_16W16D16S16C_opt23_midfix_batch/chrome_trace_rank0_rank0.json"),
]
res = {{}}
for lbl, p in pairs:
    if not os.path.isfile(p): continue
    evs = json.load(open(p))["traceEvents"]
    g_envs = [e for e in evs if e.get("name") == "pool_envelope" and e.get("cat") == "G_GMM"]
    g_end = max(e["ts"] + e["dur"] for e in g_envs)
    comp = ("GMM1", "GMM2", "SharedGMM1", "SharedGMM2")
    by_tid = {{}}
    for e in evs:
        if e.get("cat") == "G" and e.get("ph") == "X" and e["tid"] >= 1:
            by_tid.setdefault(e["tid"], []).append(e)
    firsts, lasts, busys, smalls, meds, bigs, fix_outs = [], [], [], [], [], [], []
    all_gaps, sh1_defers = [], []
    fix_in, fix_out = 0, 0
    for tid in range(1, 32):
        lst = by_tid.get(tid, [])
        tiles = sorted([e for e in lst if e["name"] in comp], key=lambda x: x["ts"])
        fixes = sorted([e for e in lst if e["name"] == "FixSync"], key=lambda x: x["ts"])
        if not tiles: continue
        firsts.append(tiles[0]["ts"])
        lasts.append(tiles[-1]["ts"] + tiles[-1]["dur"])
        busys.append(sum(e["dur"] for e in tiles))
        for t, f in zip(tiles, fixes):
            if t["name"] == "SharedGMM1":
                sh1_defers.append((f["ts"] + f["dur"]) - (t["ts"] + t["dur"]))
        fout = 0.0
        for f in fixes:
            if any(t["ts"] - 0.05 <= f["ts"] and f["ts"] + f["dur"] <= t["ts"] + t["dur"] + 0.05 for t in tiles):
                fix_in += 1
            else:
                fix_out += 1; fout += f["dur"]
        fix_outs.append(fout)
        sg = mg = bg = 0.0
        for i in range(len(tiles) - 1):
            g = max(0.0, tiles[i+1]["ts"] - (tiles[i]["ts"] + tiles[i]["dur"]))
            all_gaps.append(g)
            if g < 6.0: sg += g
            elif g < 15.0: mg += g
            else: bg += g
        smalls.append(sg); meds.append(mg); bigs.append(bg)
    all_tiles = [e for tid in range(1, 32) for e in by_tid.get(tid, []) if e["name"] in comp]
    t_lo, t_hi = min(firsts), max(lasts)
    valleys = []
    in_v, v0, t = False, 0.0, t_lo
    while t < t_hi:
        act = sum(1 for e in all_tiles if e["ts"] <= t < e["ts"] + e["dur"])
        if act <= 8 and not in_v: in_v, v0 = True, t
        elif act > 8 and in_v:
            if t - v0 >= 6.0: valleys.append([round(v0,1), round(t,1), round(t-v0,1)])
            in_v = False
        t += 1.0
    all_gaps.sort(); n = len(all_gaps)
    g_fix_all = [e["dur"] for e in evs if e.get("name") == "FixSync"]
    res[lbl] = {{
        "g_end": round(g_end, 1),
        "busy": round(statistics.mean(busys), 1),
        "small_lt6": round(statistics.mean(smalls), 1),
        "med_6_15": round(statistics.mean(meds), 1),
        "big_ge15": round(statistics.mean(bigs), 1),
        "tail": round(statistics.mean(g_end - x for x in lasts), 1),
        "gap_p50_p90_max": [round(all_gaps[n//2],2), round(all_gaps[int(n*0.9)],2), round(all_gaps[-1],2)],
        "fix_mean": round(statistics.mean(g_fix_all), 2) if g_fix_all else 0,
        "fix_in_out": [fix_in, fix_out],
        "sh1_defer_p50_max": [round(sorted(sh1_defers)[len(sh1_defers)//2],1), round(max(sh1_defers),1)] if sh1_defers else [],
        "valleys_le8": valleys,
    }}

tar_path = "/tmp/ep64_12_13_traces.tar.xz"
with tarfile.open(tar_path, "w:xz") as tf:
    for c in ["12_ep64_bs1024_L6_F1_16W16D16S16C_opt23_midfix_batch", "13_ep64_bs1024_L6_F0_16W16D16S16C_opt23_midfix_batch"]:
        d = os.path.join(root, c)
        if not os.path.isdir(d): continue
        for fn in sorted(os.listdir(d)):
            fp = os.path.join(d, fn)
            if os.path.isfile(fp): tf.add(fp, arcname=f"{{c}}/{{fn}}")
print("COMPARE_JSON=" + json.dumps(res))
RPY"""
_, c_out, _ = exec_w0(cmp_and_pack, timeout=90)
for line in c_out.splitlines():
    if line.startswith("COMPARE_JSON="):
        report["bubble_compare"] = json.loads(line.split("=", 1)[1])

# 5. Pull 12+13 tarball to green optimization records via banner-safe base64
_, b64_out, _ = exec_w0("base64 -w 0 /tmp/ep64_12_13_traces.tar.xz", timeout=90)
raw = base64.b64decode(b64_out.strip())
os.makedirs(DST_GREEN, exist_ok=True)
local_tar = os.path.join(DST_GREEN, "_ep64_12_13_traces.tar.xz")
open(local_tar, "wb").write(raw)
delivered = 0
total_bytes = 0
with tarfile.open(local_tar, "r:xz") as tf:
    for src_name, dst_dir, _, _ in CASES:
        full_dst = os.path.join(DST_GREEN, dst_dir)
        os.makedirs(full_dst, exist_ok=True)
        for m in tf.getmembers():
            if not m.isfile() or not m.name.startswith(src_name + "/"):
                continue
            base = os.path.basename(m.name)
            out_name = (base[:-5] + "_" + src_name.split("_", 1)[1] + ".json") if (base.startswith("chrome_trace_") and base.endswith(".json")) else base
            out_path = os.path.join(full_dst, out_name)
            with tf.extractfile(m) as rf, open(out_path, "wb") as wf:
                data = rf.read()
                wf.write(data)
                total_bytes += len(data)
            delivered += 1
os.remove(local_tar)
report["archived"] = {"files": delivered, "total_bytes": total_bytes, "tar_bytes": len(raw)}

print(json.dumps(report, ensure_ascii=False))
