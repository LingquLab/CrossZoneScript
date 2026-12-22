import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")

remote_py = r"""python3 - <<'RPY'
import json

p = "/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/20261222_092028_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923/summary/08_ep64_bs1024_L6_F1_16W16D16S16C_opt23/chrome_trace_rank0_rank0.json"
evs = json.load(open(p))["traceEvents"]

# 1. Shared expert chain: SharedGMM1 -> FixSync -> S_Slice -> SharedGMM2
sh1 = [e for e in evs if e.get("name") == "SharedGMM1"]
sh2 = [e for e in evs if e.get("name") == "SharedGMM2"]
sh_slots = sorted(set(e["args"]["a0"] for e in sh1))
print("=== 1. SHARED EXPERT CHAIN (blocks:", sh_slots, ") ===")
for sl in sh_slots:
    g1 = [e for e in sh1 if e["args"]["a0"] == sl]
    g2 = [e for e in sh2 if e["args"]["a0"] == sl]
    ss = [e for e in evs if e.get("name") == "S_Slice" and e["args"]["a0"] == sl]
    sp = [e for e in evs if e.get("name") == "S_WaitPlan" and e["ts"] < 150]
    d_env = [e for e in evs if e.get("name") == "RecvBlockEnvelope" and e["args"]["a0"] == sl]
    # Also find when GUReady actually fired (chronological FixSync after each SharedGMM1)
    print(f"  blk={sl:2d}: n_g1={len(g1)} [{min(e['ts'] for e in g1):.1f}..{max(e['ts']+e['dur'] for e in g1):.1f}] | "
          f"S_Slice(n={len(ss)}) [{min(e['ts'] for e in ss) if ss else -1:.1f}..{max(e['ts']+e['dur'] for e in ss) if ss else -1:.1f}] | "
          f"n_g2={len(g2)} [{min(e['ts'] for e in g2) if g2 else -1:.1f}..{max(e['ts']+e['dur'] for e in g2) if g2 else -1:.1f}]")

# Also check S_WaitPlan and S_WaitGU in [0..150]
swp = [e for e in evs if e.get("name") == "S_WaitPlan"]
swg = [e for e in evs if e.get("name") == "S_WaitGU" and e["ts"] < 140]
print(f"  S_WaitPlan(n={len(swp)}): ts=[{min(e['ts'] for e in swp):.1f}..{max(e['ts']+e['dur'] for e in swp):.1f}], max_end={max(e['ts']+e['dur'] for e in swp):.1f}")
if swg:
    print(f"  S_WaitGU(<140us, n={len(swg)}): min_ts={min(e['ts'] for e in swg):.1f}, max_end={max(e['ts']+e['dur'] for e in swg):.1f}")

# Check ALL G tiles in [30..160] by type & count every 10us
g_all = [e for e in evs if e.get("cat") == "G" and e.get("ph") == "X" and e["name"] in ("GMM1","GMM2","SharedGMM1","SharedGMM2")]
print("  G active count [35..155 us] every 10us (Sh1/Sh2/G1/G2):")
for t in range(35, 160, 10):
    c = {k: sum(1 for e in g_all if e["name"]==k and e["ts"] <= t < e["ts"]+e["dur"]) for k in ("SharedGMM1","SharedGMM2","GMM1","GMM2")}
    print(f"    t={t:3d}us: Sh1={c['SharedGMM1']:2d} Sh2={c['SharedGMM2']:2d} G1={c['GMM1']:2d} G2={c['GMM2']:2d} (tot={sum(c.values()):2d})")

# Check if any FixSync for SharedGMM1 was deferred!
by_tid_g = {}
for e in evs:
    if e.get("cat") == "G" and e.get("ph") == "X" and e["name"] in ("GMM1","GMM2","SharedGMM1","SharedGMM2","FixSync"):
        by_tid_g.setdefault(e["tid"], []).append(e)
sh1_defers = []
for tid, lst in by_tid_g.items():
    lst.sort(key=lambda x: (x["ts"], 0 if x["name"]!="FixSync" else 1))
    tiles = [e for e in lst if e["name"] != "FixSync"]
    fixes = [e for e in lst if e["name"] == "FixSync"]
    for t, f in zip(tiles, fixes):
        if t["name"] == "SharedGMM1":
            sh1_defers.append((t["args"]["a0"], t["args"]["a1"], round(t["ts"]+t["dur"],1), round(f["ts"]+f["dur"],1), round((f["ts"]+f["dur"])-(t["ts"]+t["dur"]),1)))
sh1_defers.sort(key=lambda x: -x[4])
print(f"  SharedGMM1 Opt-4 defer (g1_end -> fix_end): cnt={len(sh1_defers)}, max={sh1_defers[0][4]}us, p50={sorted(x[4] for x in sh1_defers)[len(sh1_defers)//2]}us, top5={sh1_defers[:5]}")

# 2. Check 430..520 us (around 453us and 498us)
print("\n=== 2. WINDOW [430 .. 520 us] (around 453us & 498us) ===")
for t in range(435, 520, 5):
    c = {k: sum(1 for e in g_all if e["name"]==k and e["ts"] <= t < e["ts"]+e["dur"]) for k in ("SharedGMM1","SharedGMM2","GMM1","GMM2")}
    print(f"  t={t:3d}us: G1={c['GMM1']:2d} G2={c['GMM2']:2d} (tot={sum(c.values()):2d})")

print("  W0 events overlapping [425..525]:")
w0 = sorted([e for e in evs if e.get("cat") == "W" and e.get("tid") == 0 and e.get("ph") == "X"
             and not (e["ts"]+e["dur"] < 425 or e["ts"] > 525)], key=lambda x: x["ts"])
for e in w0:
    print(f"    W0 {e['name']:14s} [{e['ts']:6.1f}..{e['ts']+e['dur']:6.1f}] dur={e['dur']:5.1f} args={e['args']}")

print("  G0 sync events in [425..525]:")
g0 = sorted([e for e in evs if e.get("cat") == "G" and e.get("tid") == 0 and e.get("ph") == "X"
             and 425 <= e["ts"] <= 525], key=lambda x: x["ts"])
for e in g0:
    print(f"    G0 {e['name']:14s} ts={e['ts']:6.1f} args={e['args']}")

print("  D_end max across all D recv blocks:")
d_envs = [e for e in evs if e.get("name") == "RecvBlockEnvelope"]
print(f"    D RecvBlockEnvelope count={len(d_envs)}, max_end={max(e['ts']+e['dur'] for e in d_envs):.1f}us")

# 3. Explain W_WaitCmd vs W_WaitWFree across W tid=0..15
print("\n=== 3. W_Weights tid=0 vs tid=1..15 event types ===")
for tid in (0, 1):
    ws = [e for e in evs if e.get("cat") == "W" and e.get("tid") == tid and e.get("ph") == "X"]
    by_n = {}
    for e in ws:
        by_n[e["name"]] = (by_n.get(e["name"], (0,0.0))[0]+1, by_n.get(e["name"], (0,0.0))[1]+e["dur"])
    print(f"  W tid={tid}: " + ", ".join(f"{k}:{c}({round(s,1)}us)" for k,(c,s) in sorted(by_n.items())))
RPY
"""

p = subprocess.run(
    [sys.executable, MA, "exec", "--input", JOB, "--workers", "worker-0", "--timeout", "60", "--json", "--cmd", remote_py],
    capture_output=True, text=True, timeout=80
)
j = json.loads(p.stdout)
print(j["workers"][0]["stdout"].strip())
