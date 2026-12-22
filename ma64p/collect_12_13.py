import base64
import json
import os
import subprocess
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")
RUN_ROOT = "/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/20261222_092028_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923"
DST_GREEN = r"D:\project\moegaMoePod\测试结果\优化记录"

CASES = [
    ("12_ep64_bs1024_L6_F1_16W16D16S16C_opt23_midfix_batch", "12_20261222_full5-opt23-midfix-batch_ep64_bs1024_L6_F1_32G16W16D16S16C"),
    ("13_ep64_bs1024_L6_F0_16W16D16S16C_opt23_midfix_batch", "13_20261222_full5-opt23-midfix-batch_ep64_bs1024_L6_F0_32G16W16D16S16C"),
]

def exec_w0(cmd, timeout=90):
    p = subprocess.run(
        [sys.executable, MA, "exec", "--input", JOB, "--workers", "worker-0", "--timeout", str(timeout), "--json", "--cmd", cmd.strip()],
        capture_output=True, text=True, timeout=timeout + 20
    )
    j = json.loads(p.stdout)
    w0 = j["workers"][0]
    return w0.get("exit_code", p.returncode), w0.get("stdout", ""), w0.get("stderr", "")

remote_py = f"""python3 - <<'RPY'
import json, statistics, os, glob, tarfile

root = "{RUN_ROOT}/summary"
log_root = "{RUN_ROOT}/nodes/worker-0/logs"
out = {{"cluster_64": {{}}, "verify_bench": {{}}, "bubbles": {{}}, "tar_bytes": 0}}

for c in ["12_ep64_bs1024_L6_F1_16W16D16S16C_opt23_midfix_batch", "13_ep64_bs1024_L6_F0_16W16D16S16C_opt23_midfix_batch"]:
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

    # Check worker-0 verify & bench summary from rank_0.log
    r0logs = sorted(glob.glob(os.path.join(log_root, c, "*", "rank_0.log")))
    if r0logs:
        txt = open(r0logs[-1]).read()
        out["verify_bench"][c] = [ln.strip() for ln in txt.splitlines() if ("FULL5_VERIFY" in ln or "FULL5_BENCH_SUMMARY" in ln or "ERROR" in ln or "FAIL" in ln)][-8:]

pairs = [
    ("08_F1_before", os.path.join(root, "08_ep64_bs1024_L6_F1_16W16D16S16C_opt23", "chrome_trace_rank0_rank0.json")),
    ("12_F1_after",  os.path.join(root, "12_ep64_bs1024_L6_F1_16W16D16S16C_opt23_midfix_batch", "chrome_trace_rank0_rank0.json")),
    ("10_F0_before", os.path.join(root, "10_ep64_bs1024_L6_F0_16W16D16S16C_opt23", "chrome_trace_rank0_rank0.json")),
    ("13_F0_after",  os.path.join(root, "13_ep64_bs1024_L6_F0_16W16D16S16C_opt23_midfix_batch", "chrome_trace_rank0_rank0.json")),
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
    all_gaps, sh1_defers = [], []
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
    # Also check G0 G_W1FreePub(exp=0) and G_W1ReadySeen(exp=3) timestamps!
    g0_w1free0 = [round(e["ts"],1) for e in evs if e.get("name") == "G_W1FreePub" and e["args"].get("a0") == 0]
    g0_w1seen3 = [round(e["ts"],1) for e in evs if e.get("name") == "G_W1ReadySeen" and e["args"].get("a0") == 3]
    out["bubbles"][lbl] = {{
        "g_end": round(g_end, 1),
        "cold_start": round(statistics.mean(firsts), 1),
        "busy": round(statistics.mean(busys), 1),
        "small_lt6": round(statistics.mean(smalls), 1),
        "med_6_15": round(statistics.mean(meds), 1),
        "big_ge15": round(statistics.mean(bigs), 1),
        "tail": round(statistics.mean(g_end - x for x in lasts), 1),
        "gap_p50_p90_max": [round(all_gaps[n//2],2), round(all_gaps[int(n*0.9)],2), round(all_gaps[-1],2)],
        "fix_mean": round(statistics.mean(g_fix_all), 2) if g_fix_all else 0,
        "fix_in_out": [fix_in, fix_out],
        "sh1_defer_p50_max": [round(sorted(sh1_defers)[len(sh1_defers)//2],1), round(max(sh1_defers),1)] if sh1_defers else [],
        "w1free0_w1seen3": [g0_w1free0[:1], g0_w1seen3[:1]],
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
out["tar_bytes"] = os.path.getsize(tar_path)
print("OUT_JSON=" + json.dumps(out))
RPY
true"""

rc, so, se = exec_w0(remote_py, timeout=90)
res = {"rc": rc, "se_tail": se[-400:] if rc != 0 else ""}
for ln in so.splitlines():
    if ln.startswith("OUT_JSON="):
        res["data"] = json.loads(ln.split("=", 1)[1])

# Pull tar if created and non-empty
if res.get("data", {}).get("tar_bytes", 0) > 100:
    brc, bso, bse = exec_w0("base64 -w 0 /tmp/ep64_12_13_traces.tar.xz", timeout=90)
    raw = base64.b64decode(bso.strip())
    os.makedirs(DST_GREEN, exist_ok=True)
    local_tar = os.path.join(DST_GREEN, "_ep64_12_13_traces.tar.xz")
    open(local_tar, "wb").write(raw)
    delivered = 0
    total_bytes = 0
    with tarfile.open(local_tar, "r:xz") as tf:
        for src_name, dst_dir in CASES:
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
    res["archived"] = {"files": delivered, "total_bytes": total_bytes, "tar_bytes": len(raw)}

print(json.dumps(res, ensure_ascii=False))
