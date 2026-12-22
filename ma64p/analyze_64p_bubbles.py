import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")

remote_py = r"""python3 - <<'RPY'
import json, statistics, os

paths = [
    ("baseline_f8e1494_F1_opt0", "/mnt/sfsturbo/tilexr/workspaces/hapi-hzy/runs/20261222_091748_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923/summary/profile_ep64_bs1024_coldl2/chrome_trace_rank0_rank0.json"),
    ("08_5121114_F1_opt23",      "/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/20261222_092028_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923/summary/08_ep64_bs1024_L6_F1_16W16D16S16C_opt23/chrome_trace_rank0_rank0.json"),
    ("10_5121114_F0_opt23",      "/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/20261222_092028_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923/summary/10_ep64_bs1024_L6_F0_16W16D16S16C_opt23/chrome_trace_rank0_rank0.json"),
]

out = {}
for label, p in paths:
    if not os.path.isfile(p):
        out[label] = {"missing": p}
        continue
    evs = json.load(open(p))["traceEvents"]
    g_envs = [e for e in evs if e.get("name") == "pool_envelope" and e.get("cat") == "G_GMM"]
    g_end = max(e["ts"] + e["dur"] for e in g_envs)
    # Find all active compute event names under cat=="G"
    comp_names = sorted(set(e["name"] for e in evs if e.get("cat") == "G" and e.get("ph") == "X"
                            and e["name"] in ("GMM1", "GMM2", "Shared", "SharedGMM1", "SharedGMM2")))
    by_tid = {}
    for e in evs:
        if e.get("cat") == "G" and e.get("ph") == "X":
            by_tid.setdefault(e["tid"], []).append(e)

    # Determine worker tids (tid 0..31 if tid 0 has compute tiles, else tid 1..31)
    t0_tiles = [e for e in by_tid.get(0, []) if e["name"] in comp_names]
    wtids = list(range(0, 32)) if len(t0_tiles) > 0 else list(range(1, 32))

    firsts, lasts, busys, smalls, meds, bigs, fix_outs, act_waits = [], [], [], [], [], [], [], []
    all_gaps = []
    fix_in, fix_out = 0, 0
    for tid in wtids:
        lst = by_tid.get(tid, [])
        tiles = sorted([e for e in lst if e["name"] in comp_names], key=lambda x: x["ts"])
        if not tiles: continue
        firsts.append(tiles[0]["ts"])
        lasts.append(tiles[-1]["ts"] + tiles[-1]["dur"])
        busys.append(sum(e["dur"] for e in tiles))
        act_waits.append(sum(e["dur"] for e in lst if e["name"] == "ActWait"))
        fout = 0.0
        for f in lst:
            if f["name"] == "FixSync":
                inside = any(t["ts"] - 0.05 <= f["ts"] and f["ts"] + f["dur"] <= t["ts"] + t["dur"] + 0.05 for t in tiles)
                if inside: fix_in += 1
                else:
                    fix_out += 1
                    fout += f["dur"]
        fix_outs.append(fout)
        sg, mg, bg = 0.0, 0.0, 0.0
        for i in range(len(tiles) - 1):
            gap = max(0.0, tiles[i+1]["ts"] - (tiles[i]["ts"] + tiles[i]["dur"]))
            all_gaps.append(gap)
            if gap < 6.0: sg += gap
            elif gap < 15.0: mg += gap
            else: bg += gap
        smalls.append(sg); meds.append(mg); bigs.append(bg)

    # Global valleys (<= 8 active AICs between min(firsts) and max(lasts), dur >= 6us)
    all_tiles = [e for tid in wtids for e in by_tid.get(tid, []) if e["name"] in comp_names]
    t_lo, t_hi = min(firsts), max(lasts)
    valleys = []
    in_v, v0 = False, 0.0
    t = t_lo
    while t < t_hi:
        act = sum(1 for e in all_tiles if e["ts"] <= t < e["ts"] + e["dur"])
        if act <= 8 and not in_v:
            in_v, v0 = True, t
        elif act > 8 and in_v:
            if t - v0 >= 6.0:
                valleys.append([round(v0, 1), round(t, 1), round(t - v0, 1)])
            in_v = False
        t += 1.0

    # W1_ReadyPub -> G_W1ReadySeen lag (if present)
    w_pubs = {(e["args"]["a0"], e["args"]["a1"]): e["ts"]
              for e in evs if e.get("name") == "W1_ReadyPub" and e.get("tid") == 0}
    g_seens = {(e["args"]["a0"], e["args"]["a1"]): e["ts"]
               for e in evs if e.get("name") == "G_W1ReadySeen" and e.get("tid") == 0}
    w1_lags = [round(g_seens[k] - w_pubs[k], 2) for k in w_pubs if k in g_seens]

    # Idle events breakdown
    idles = {}
    for tid in wtids:
        for e in by_tid.get(tid, []):
            if e["name"].startswith("G_Idle_"):
                idles[e["name"]] = idles.get(e["name"], 0.0) + e["dur"] / len(wtids)

    all_gaps.sort()
    n_g = len(all_gaps)
    out[label] = {
        "n_workers": len(wtids),
        "comp_names": comp_names,
        "g_end_us": round(g_end, 1),
        "cold_start_us": round(statistics.mean(firsts), 1),
        "busy_us": round(statistics.mean(busys), 1),
        "small_gap_lt6_us": round(statistics.mean(smalls), 1),
        "med_gap_6_15_us": round(statistics.mean(meds), 1),
        "big_gap_ge15_us": round(statistics.mean(bigs), 1),
        "tail_us": round(statistics.mean(g_end - x for x in lasts), 1),
        "fix_in_out": [fix_in, fix_out],
        "fix_out_us_per_aic": round(statistics.mean(fix_outs), 1),
        "act_wait_us_per_aic": round(statistics.mean(act_waits), 2),
        "gap_p50_p90_max": [round(all_gaps[n_g//2], 2), round(all_gaps[int(n_g*0.9)], 2), round(all_gaps[-1], 2)] if n_g else [],
        "valleys_le8_ge6us": valleys,
        "w1_lag_mean_max": [round(statistics.mean(w1_lags), 2), max(w1_lags)] if w1_lags else [],
        "idles_per_aic": {k: round(v, 1) for k, v in sorted(idles.items())},
        "t0_tile_cnt": len(t0_tiles),
    }

print(json.dumps(out))
RPY
"""

p = subprocess.run(
    [sys.executable, MA, "exec", "--input", JOB, "--workers", "worker-0", "--timeout", "60", "--json", "--cmd", remote_py],
    capture_output=True, text=True, timeout=80
)
j = json.loads(p.stdout)
print(j["workers"][0]["stdout"].strip())
