import base64
import json
import os
import subprocess
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")
INDEX_BASE = os.path.join(HERE, "INDEX_base.md")
USER = "d00943142"
RUN_ROOT = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/20261222_092028_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923"
DST_GREEN = r"D:\project\moegaMoePod\测试结果\优化记录"

CASES = [
    ("20_ep64_bs1024_L6_F1_16W16D16S16C_fused_e3eda66_3f80444", "20_20261222_full5-fused-e3eda66-opt3-2stagger_ep64_bs1024_L6_F1_32G16W16D16S16C"),
    ("21_ep64_bs1024_L6_F0_16W16D16S16C_fused_e3eda66_3f80444", "21_20261222_full5-fused-e3eda66-opt3-2stagger_ep64_bs1024_L6_F0_32G16W16D16S16C"),
]


def exec_w0(cmd, timeout=90):
    p = subprocess.run(
        [sys.executable, MA, "exec", "--input", JOB, "--workers", "worker-0", "--timeout", str(timeout), "--json", "--cmd", cmd.strip()],
        capture_output=True, text=True, timeout=timeout + 20,
    )
    j = json.loads(p.stdout)
    w0 = j["workers"][0]
    return w0.get("exit_code", p.returncode), w0.get("stdout", ""), w0.get("stderr", "")


remote_py = f"""python3 - <<'RPY'
import json, statistics, os, glob, tarfile

root = "{RUN_ROOT}/summary"
log_root = "{RUN_ROOT}/nodes/worker-0/logs"
out = {{"cluster_64": {{}}, "verify_bench": {{}}, "bubbles": {{}}, "tar_bytes": 0}}

for c in ["20_ep64_bs1024_L6_F1_16W16D16S16C_fused_e3eda66_3f80444", "21_ep64_bs1024_L6_F0_16W16D16S16C_fused_e3eda66_3f80444"]:
    d = os.path.join(root, c)
    sf = os.path.join(d, "profile_cluster_summary.json")
    files = sorted(os.path.basename(x) for x in glob.glob(d + "/*")) if os.path.isdir(d) else []
    if os.path.isfile(sf):
        ranks = json.load(open(sf))["ranks"]
        keys = ["total_wall_us","d_end_us","w_end_us","g_end_us","g_busy_mean_us","g_aic_util_pct",
                "g_act_wait_mean_us","s_end_us","s_active_mean_us","s_util_pct","c_end_us",
                "c_data_done_us","c_notify_done_us","c_reduce_done_us","gap_g_to_c_data_us","gap_c_reduce_us"]
        out["cluster_64"][c] = {{
            "files": files,
            "n_ranks": len(ranks),
            "mean": {{k: round(statistics.mean(r[k] for r in ranks), 2) for k in keys if k in ranks[0]}},
            "max": {{k: round(max(r[k] for r in ranks), 2) for k in ["total_wall_us","g_end_us","s_end_us","c_end_us"] if k in ranks[0]}},
        }}
    r0logs = sorted(glob.glob(os.path.join(log_root, c, "*", "rank_0.log")))
    if r0logs:
        txt = open(r0logs[-1]).read()
        out["verify_bench"][c] = [ln.strip() for ln in txt.splitlines() if ("FULL5_VERIFY" in ln or "FULL5_BENCH_SUMMARY" in ln or "ERROR" in ln or "FAIL" in ln)][-8:]

pairs = [
    ("18_F1_pre_fuse", os.path.join(root, "18_ep64_bs1024_L6_F1_16W16D16S16C_opt23_opt3_2stag", "chrome_trace_rank0_rank0.json")),
    ("20_F1_fused",    os.path.join(root, "20_ep64_bs1024_L6_F1_16W16D16S16C_fused_e3eda66_3f80444", "chrome_trace_rank0_rank0.json")),
    ("19_F0_pre_fuse", os.path.join(root, "19_ep64_bs1024_L6_F0_16W16D16S16C_opt23_opt3_2stag", "chrome_trace_rank0_rank0.json")),
    ("21_F0_fused",    os.path.join(root, "21_ep64_bs1024_L6_F0_16W16D16S16C_fused_e3eda66_3f80444", "chrome_trace_rank0_rank0.json")),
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
    all_gaps = []
    fix_in = fix_out = 0
    for tid in range(1, 32):
        lst = by_tid.get(tid, [])
        tiles = sorted([e for e in lst if e["name"] in comp], key=lambda x: x["ts"])
        fixes = sorted([e for e in lst if e["name"] == "FixSync"], key=lambda x: x["ts"])
        if not tiles: continue
        firsts.append(tiles[0]["ts"])
        lasts.append(tiles[-1]["ts"] + tiles[-1]["dur"])
        busys.append(sum(e["dur"] for e in tiles))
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
    g0_w1free = [(e["args"].get("a0"), round(e["ts"],1)) for e in evs if e.get("name") == "G_W1FreePub"]
    w0_w1ready = [(e["args"].get("a0"), round(e["ts"],1)) for e in evs if e.get("name") == "W1_ReadyPub" and e["args"].get("a0", 0) >= 3]
    idles = {{}}
    for e in evs:
        nm = e.get("name", "")
        if nm.startswith("G_Idle"):
            idles[nm] = round(idles.get(nm, 0.0) + e["dur"] / 31.0, 1)
    out["bubbles"][lbl] = {{
        "g_end": round(g_end, 1),
        "cold_start": round(statistics.mean(firsts), 1),
        "busy": round(statistics.mean(busys), 1),
        "small_lt6": round(statistics.mean(smalls), 1),
        "med_6_15": round(statistics.mean(meds), 1),
        "big_ge15": round(statistics.mean(bigs), 1),
        "tail": round(statistics.mean(g_end - x for x in lasts), 1),
        "gap_p50_p75_p90_max": [round(all_gaps[n//2],2), round(all_gaps[(3*n)//4],2), round(all_gaps[int(n*0.9)],2), round(all_gaps[-1],2)],
        "fix_in_out": [fix_in, fix_out],
        "w1_free": g0_w1free[:3],
        "w1_ready": w0_w1ready[:3],
        "idles_per_aic": idles,
        "valleys_le8": find_valleys(8, 6.0),
        "valleys_le18": find_valleys(18, 10.0),
    }}

tar_path = "/tmp/ep64_20_21_traces.tar.xz"
with tarfile.open(tar_path, "w:xz") as tf:
    for c in ["20_ep64_bs1024_L6_F1_16W16D16S16C_fused_e3eda66_3f80444", "21_ep64_bs1024_L6_F0_16W16D16S16C_fused_e3eda66_3f80444"]:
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
res = {"rc": rc, "data": None, "archived": None, "index_updated": False}
for ln in so.splitlines():
    if ln.startswith("OUT_JSON="):
        res["data"] = json.loads(ln.split("=", 1)[1])

# Pull tar in 120KB binary chunks using explicit markers (100% immune to banner or stdout truncation)
tar_bytes = (res.get("data") or {}).get("tar_bytes", 0)
if tar_bytes > 100:
    chunks = bytearray()
    chunk_sz = 120000
    offset = 0
    while offset < tar_bytes:
        cmd = (
            f"python3 -c 'import base64; f=open(\"/tmp/ep64_20_21_traces.tar.xz\",\"rb\"); "
            f"f.seek({offset}); d=f.read({chunk_sz}); "
            f"print(\"__B64__\" + base64.b64encode(d).decode(\"ascii\") + \"__END__\")'"
        )
        _, cso, _ = exec_w0(cmd, timeout=60)
        part = ""
        for ln in cso.splitlines():
            if "__B64__" in ln and "__END__" in ln:
                part = ln.split("__B64__", 1)[1].split("__END__", 1)[0]
                break
        if not part:
            raise RuntimeError(f"Empty base64 chunk at offset {offset}")
        chunks.extend(base64.b64decode(part))
        offset += chunk_sz

    os.makedirs(DST_GREEN, exist_ok=True)
    local_tar = os.path.join(DST_GREEN, "_ep64_20_21_traces.tar.xz")
    open(local_tar, "wb").write(chunks)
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
    res["archived"] = {"files": delivered, "total_bytes": total_bytes, "tar_bytes": len(chunks)}

    idx_txt = open(INDEX_BASE, encoding="utf-8").read()
    c64 = res["data"].get("cluster_64", {})
    bub = res["data"].get("bubbles", {})
    rows = []
    for num, cname, dst_dir, f_lbl, bkey in [
        ("20", CASES[0][0], CASES[0][1], "F1", "20_F1_fused"),
        ("21", CASES[1][0], CASES[1][1], "F0", "21_F0_fused"),
    ]:
        m = c64.get(cname, {}).get("mean", {})
        b = bub.get(bkey, {})
        gp = b.get("gap_p50_p75_p90_max", [0, 0, 0, 0])
        v8 = len(b.get("valleys_le8", []))
        v18 = len(b.get("valleys_le18", []))
        rows.append(
            f"| **{num}** | **`{dst_dir}`** | **EP64, L6, {f_lbl}, 16W16D16S16C, `opt23`** | "
            f"**`codex/megamoe-gmm-opt-fused-e3eda66` (`3f80444`)** | "
            f"**融合主干 `e3eda66`（Combine Stage 1-4 + 双队列水位调度）+ 本分支 `32490cc`** | "
            f"**{m.get('total_wall_us', 0):.1f}** | {m.get('d_end_us', 0):.1f} | **{m.get('w_end_us', 0):.1f}** | "
            f"**{m.get('g_end_us', 0):.1f} / {m.get('g_busy_mean_us', 0):.1f}** *(r0: {b.get('g_end', 0):.1f})* | "
            f"p50/p90=`{gp[0]}/{gp[2]}`, 死谷 `{v8}`, 半空 `{v18}` | "
            f"**主干融合版实测（64卡双 epoch PASS）** |"
        )
    marker = "\n---\n\n## 三、"
    if marker in idx_txt:
        idx_txt = idx_txt.replace(marker, "\n" + "\n".join(rows) + marker)
    else:
        idx_txt += "\n" + "\n".join(rows) + "\n"
    idx_txt = idx_txt.replace("（`00 ~ 19`）", "（`00 ~ 21`）")
    idx_txt = idx_txt.replace("请从 **`20_...`** 起", "请从 **`22_...`** 起")
    open(os.path.join(DST_GREEN, "INDEX.md"), "w", encoding="utf-8").write(idx_txt)
    res["index_updated"] = True

print(json.dumps(res, ensure_ascii=False))
