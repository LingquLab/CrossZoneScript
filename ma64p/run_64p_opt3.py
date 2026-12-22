import base64
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")
PATCH = os.path.join(HERE, "our_opt3.patch")
USER = "d00943142"
SRC_REPO = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/DeepGEMM-Ascend-5121114"
DST_REPO = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/DeepGEMM-Ascend-opt3"
RUN_ROOT = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/20261222_092028_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923"
LOCAL_TMP = f"/tmp/tilexr/{USER}/ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923"
TX = "/mnt/sfsturbo/tilexr/workspaces/c00996840/installs/tilexr-sdk"
CANN_ENV = "/usr/local/Ascend/cann-9.2.2/set_env.sh"
MASTER_IP = "10.129.108.192"
DST_GREEN = r"D:\project\moegaMoePod\测试结果\优化记录"

CASES = [
    ("14_ep64_bs1024_L6_F1_16W16D16S16C_opt23_opt3", "14_20261222_full5-opt23-opt3-noddr-prefetch_ep64_bs1024_L6_F1_32G16W16D16S16C", 1, 30),
    ("15_ep64_bs1024_L6_F0_16W16D16S16C_opt23_opt3", "15_20261222_full5-opt23-opt3-noddr-prefetch_ep64_bs1024_L6_F0_32G16W16D16S16C", 0, 31),
]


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


report = {
    "patch_upload": None,
    "build": None,
    "idle_verified": False,
    "run_times_s": {},
    "restarted_keepalive": None,
    "analysis": None,
    "archived": None,
}

# 1. Upload patch via modelarts_workers upload --kind repo (avoids Windows 32KB cmdline limit)
parent_td = tempfile.mkdtemp(prefix="ma_up_")
try:
    patch_dir = os.path.join(parent_td, "patch-opt3")
    os.makedirs(patch_dir, exist_ok=True)
    shutil.copy2(PATCH, os.path.join(patch_dir, "our_opt3.patch"))
    urc, uout, uerr = run_ma(["upload", "--input", JOB, "--src", patch_dir, "--kind", "repo", "--user", USER, "--json"], timeout=90)
    report["patch_upload"] = {"rc": urc, "ok": (urc == 0), "tail": uout[-300:], "err": uerr[-300:] if urc != 0 else ""}
finally:
    shutil.rmtree(parent_td, ignore_errors=True)

if not report["patch_upload"]["ok"]:
    print(json.dumps(report, ensure_ascii=False))
    sys.exit(0)

# 2. Patch & CPU-build on worker-0 (zero NPU touch)
build_cmd = f"""set -eo pipefail
TMP_REPO="{DST_REPO}.staging.$$"
LOCAL_BUILD="{LOCAL_TMP}/build/pooled_full5_opt3"
PATCH_FILE="/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/patch-opt3/our_opt3.patch"
rm -rf "$TMP_REPO" "$LOCAL_BUILD"
mkdir -p "$TMP_REPO" "$LOCAL_BUILD"
tar -cf - --exclude='.git' --exclude='.build' --exclude='build' -C "{SRC_REPO}" . | tar -xf - -C "$TMP_REPO"
cp "$PATCH_FILE" "$TMP_REPO/our_opt3.patch"
(cd "$TMP_REPO" && patch -p1 --batch < our_opt3.patch && rm -f our_opt3.patch)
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
echo "BUILD_OPT3_OK"
"""
b_rc, b_out, b_err = exec_w0(build_cmd, timeout=300)
report["build"] = {
    "rc": b_rc,
    "ok": ("BUILD_OPT3_OK" in b_out),
    "tail": b_out[-1000:],
    "err": b_err[-600:] if "BUILD_OPT3_OK" not in b_out else "",
}
if not report["build"]["ok"]:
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

try:
    # 3. Stop keep-alive train.py across all 8 workers and refresh NFS cache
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

    # 4. Run 14 (F=1) and 15 (F=0) with default 16W+16D+16S+16C and --gmm-opt 23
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
        exec_all(run_cmd, timeout=220)
        report["run_times_s"][cname] = round(time.time() - t0, 1)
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

# 5. Deep bubble, W-handoff, and tile-gap comparison (08 -> 12 -> 14 and 10 -> 13 -> 15) + pack 14 & 15
remote_py = f"""python3 - <<'RPY'
import json, statistics, os, glob, tarfile

root = "{RUN_ROOT}/summary"
log_root = "{RUN_ROOT}/nodes/worker-0/logs"
out = {{"cluster_64": {{}}, "verify_bench": {{}}, "bubbles": {{}}, "tar_bytes": 0}}

for c in ["14_ep64_bs1024_L6_F1_16W16D16S16C_opt23_opt3", "15_ep64_bs1024_L6_F0_16W16D16S16C_opt23_opt3"]:
    d = os.path.join(root, c)
    sf = os.path.join(d, "profile_cluster_summary.json")
    files = sorted(os.path.basename(x) for x in glob.glob(d + "/*")) if os.path.isdir(d) else []
    if os.path.isfile(sf):
        ranks = json.load(open(sf))["ranks"]
        keys = ["total_wall_us","d_end_us","w_end_us","g_end_us","g_busy_mean_us","g_aic_util_pct",
                "g_act_wait_mean_us","s_end_us","s_active_mean_us","s_util_pct","c_end_us",
                "c_data_done_us","c_reduce_done_us","gap_g_to_c_data_us","gap_c_reduce_us"]
        out["cluster_64"][c] = {{
            "files": files,
            "n_ranks": len(ranks),
            "mean": {{k: round(statistics.mean(r[k] for r in ranks), 2) for k in keys if k in ranks[0]}},
            "max": {{k: round(max(r[k] for r in ranks), 2) for k in ["total_wall_us","g_end_us","s_end_us","c_end_us"] if k in ranks[0]}},
        }}
    else:
        out["cluster_64"][c] = {{"files": files, "missing_summary": True}}

    r0logs = sorted(glob.glob(os.path.join(log_root, c, "*", "rank_0.log")))
    if r0logs:
        txt = open(r0logs[-1]).read()
        out["verify_bench"][c] = [ln.strip() for ln in txt.splitlines() if ("FULL5_VERIFY" in ln or "FULL5_BENCH_SUMMARY" in ln or "ERROR" in ln or "FAIL" in ln)][-8:]

pairs = [
    ("08_F1_opt0", os.path.join(root, "08_ep64_bs1024_L6_F1_16W16D16S16C_opt23", "chrome_trace_rank0_rank0.json")),
    ("12_F1_opt2", os.path.join(root, "12_ep64_bs1024_L6_F1_16W16D16S16C_opt23_midfix_batch", "chrome_trace_rank0_rank0.json")),
    ("14_F1_opt3", os.path.join(root, "14_ep64_bs1024_L6_F1_16W16D16S16C_opt23_opt3", "chrome_trace_rank0_rank0.json")),
    ("10_F0_opt0", os.path.join(root, "10_ep64_bs1024_L6_F0_16W16D16S16C_opt23", "chrome_trace_rank0_rank0.json")),
    ("13_F0_opt2", os.path.join(root, "13_ep64_bs1024_L6_F0_16W16D16S16C_opt23_midfix_batch", "chrome_trace_rank0_rank0.json")),
    ("15_F0_opt3", os.path.join(root, "15_ep64_bs1024_L6_F0_16W16D16S16C_opt23_opt3", "chrome_trace_rank0_rank0.json")),
]
comp = ("GMM1", "GMM2", "SharedGMM1", "SharedGMM2")
for lbl, p in pairs:
    if not os.path.isfile(p): continue
    evs = json.load(open(p))["traceEvents"]
    g_envs = [e for e in evs if e.get("name") == "pool_envelope" and e.get("cat") == "G_GMM"]
    g_end = max(e["ts"] + e["dur"] for e in g_envs)
    by_tid = {{}}
    for e in evs:
        if e.get("cat") == "G" and e.get("ph") == "X" and e["tid"] >= 1:
            by_tid.setdefault(e["tid"], []).append(e)
    firsts, lasts, busys, smalls, meds, bigs = [], [], [], [], [], []
    all_gaps, sh1_defers, tid1_gaps = [], [], []
    fix_in = fix_out = 0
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
        for f in fixes:
            if any(t["ts"] - 0.05 <= f["ts"] and f["ts"] + f["dur"] <= t["ts"] + t["dur"] + 0.05 for t in tiles):
                fix_in += 1
            else:
                fix_out += 1
        sg = mg = bg = 0.0
        for i in range(len(tiles) - 1):
            g = max(0.0, tiles[i+1]["ts"] - (tiles[i]["ts"] + tiles[i]["dur"]))
            all_gaps.append(g)
            if tid == 1 and len(tid1_gaps) < 20:
                tid1_gaps.append(round(g, 2))
            if g < 6.0: sg += g
            elif g < 15.0: mg += g
            else: bg += g
        smalls.append(sg); meds.append(mg); bigs.append(bg)
    all_tiles = [e for tid in range(1, 32) for e in by_tid.get(tid, []) if e["name"] in comp]
    t_lo, t_hi = min(firsts), max(lasts)

    def find_valleys(thresh, min_dur):
        vs = []
        in_v, v0, mn, t = False, 0.0, 99, t_lo
        while t < t_hi:
            act = sum(1 for e in all_tiles if e["ts"] <= t < e["ts"] + e["dur"])
            if act <= thresh:
                if not in_v: in_v, v0, mn = True, t, act
                else: mn = min(mn, act)
            elif in_v:
                if t - v0 >= min_dur: vs.append([round(v0,1), round(t,1), round(t-v0,1), mn])
                in_v = False
            t += 1.0
        if in_v and t_hi - v0 >= min_dur:
            vs.append([round(v0,1), round(t_hi,1), round(t_hi-v0,1), mn])
        return vs

    all_gaps.sort(); n = len(all_gaps)
    g_fix_all = [e["dur"] for e in evs if e.get("name") == "FixSync"]
    mte2_all = [e["dur"] for e in evs if e.get("name") == "Mte2Retire"]
    w_bar_all = [e["dur"] for e in evs if e.get("name") == "W_BarrierWait"]
    g0_w1free0 = [round(e["ts"],1) for e in evs if e.get("name") == "G_W1FreePub" and e["args"].get("a0") == 0]
    w0_w1ready3 = [round(e["ts"],1) for e in evs if e.get("name") == "W1_ReadyPub" and e["args"].get("a0") == 3]
    g0_w1seen3 = [round(e["ts"],1) for e in evs if e.get("name") == "G_W1ReadySeen" and e["args"].get("a0") == 3]
    out["bubbles"][lbl] = {{
        "g_end": round(g_end, 1),
        "cold_start": round(statistics.mean(firsts), 1),
        "busy": round(statistics.mean(busys), 1),
        "small_lt6": round(statistics.mean(smalls), 1),
        "med_6_15": round(statistics.mean(meds), 1),
        "big_ge15": round(statistics.mean(bigs), 1),
        "tail": round(statistics.mean(g_end - x for x in lasts), 1),
        "gap_q25_50_75_90_max": [round(all_gaps[n//4],2), round(all_gaps[n//2],2), round(all_gaps[(3*n)//4],2), round(all_gaps[int(n*0.9)],2), round(all_gaps[-1],2)],
        "fix_mean": round(statistics.mean(g_fix_all), 2) if g_fix_all else 0,
        "fix_in_out": [fix_in, fix_out],
        "mte2_mean": round(statistics.mean(mte2_all), 2) if mte2_all else 0,
        "w_bar_mean": round(statistics.mean(w_bar_all), 2) if w_bar_all else 0,
        "w1_handoff": [g0_w1free0[:1], w0_w1ready3[:1], g0_w1seen3[:1]],
        "sh1_defer_p50_max": [round(sorted(sh1_defers)[len(sh1_defers)//2],1), round(max(sh1_defers),1)] if sh1_defers else [],
        "valleys_le8": find_valleys(8, 6.0),
        "valleys_le18": find_valleys(18, 10.0),
        "tid1_first15_gaps": tid1_gaps[:15],
    }}

tar_path = "/tmp/ep64_14_15_traces.tar.xz"
with tarfile.open(tar_path, "w:xz") as tf:
    for c in ["14_ep64_bs1024_L6_F1_16W16D16S16C_opt23_opt3", "15_ep64_bs1024_L6_F0_16W16D16S16C_opt23_opt3"]:
        d = os.path.join(root, c)
        if not os.path.isdir(d): continue
        for fn in sorted(os.listdir(d)):
            fp = os.path.join(d, fn)
            if os.path.isfile(fp): tf.add(fp, arcname=f"{{c}}/{{fn}}")
out["tar_bytes"] = os.path.getsize(tar_path)
print("OUT_JSON=" + json.dumps(out))
RPY
true"""

rc, so, se = exec_w0(remote_py, timeout=90)
an = {"rc": rc, "se_tail": se[-400:] if rc != 0 else ""}
for ln in so.splitlines():
    if ln.startswith("OUT_JSON="):
        an["data"] = json.loads(ln.split("=", 1)[1])
report["analysis"] = an

# 6. Pull 14+15 tarball to green via banner-safe base64 and update INDEX.md
if an.get("data", {}).get("tar_bytes", 0) > 100:
    brc, bso, bse = exec_w0("base64 -w 0 /tmp/ep64_14_15_traces.tar.xz", timeout=90)
    raw = base64.b64decode(bso.strip())
    os.makedirs(DST_GREEN, exist_ok=True)
    local_tar = os.path.join(DST_GREEN, "_ep64_14_15_traces.tar.xz")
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
