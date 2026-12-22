import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")

remote_py = r"""python3 - <<'RPY'
import json

p = "/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/20261222_092028_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923/summary/12_ep64_bs1024_L6_F1_16W16D16S16C_opt23_midfix_batch/chrome_trace_rank0_rank0.json"
evs = json.load(open(p))["traceEvents"]
comp = ("GMM1", "GMM2", "SharedGMM1", "SharedGMM2")
g_tiles = [e for e in evs if e.get("cat") == "G" and e.get("ph") == "X" and e["tid"] >= 1 and e["name"] in comp]

print("=== 1. Active AIC count (out of 31) every 10us across [35..785 us] ===")
low_wins = []
in_l, l0 = False, 0
for t in range(35, 790, 5):
    c = {k: sum(1 for e in g_tiles if e["name"]==k and e["ts"] <= t < e["ts"]+e["dur"]) for k in comp}
    tot = sum(c.values())
    if t % 10 == 5 or tot <= 18:
        mark = "  <-- LOW!" if tot <= 18 else ""
        if t % 10 == 5 or tot <= 15:
            print(f"  t={t:3d}us: Sh1={c['SharedGMM1']:2d} Sh2={c['SharedGMM2']:2d} G1={c['GMM1']:2d} G2={c['GMM2']:2d} | tot={tot:2d}/31{mark}")
    if tot <= 18 and not in_l: in_l, l0 = True, t
    elif tot > 18 and in_l:
        if t - l0 >= 10: low_wins.append((l0, t, t - l0))
        in_l = False

print("\n=== 2. All half-empty windows (<=18/31 AICs active, dur>=10us) ===")
for a, b, d in low_wins:
    # Find min active in [a, b]
    mn = min(sum(1 for e in g_tiles if e["ts"] <= t < e["ts"]+e["dur"]) for t in range(a, b, 2))
    print(f"  [{a:3d} .. {b:3d}] dur={d:2d}us, min_active={mn:2d}/31")
    # Show W0, G0, D, S around [a-10 .. b+10]
    for e in sorted([x for x in evs if x.get("cat")=="W" and x.get("tid")==0 and x.get("ph")=="X" and not (x["ts"]+x["dur"]<a-5 or x["ts"]>b+5)], key=lambda x: x["ts"]):
        print(f"    W0 {e['name']:14s} [{e['ts']:5.1f}..{e['ts']+e['dur']:5.1f}] exp={e['args']['a0']}")
    for e in sorted([x for x in evs if x.get("cat")=="G" and x.get("tid")==0 and x.get("ph")=="X" and a-10<=x["ts"]<=b+10], key=lambda x: x["ts"]):
        print(f"    G0 {e['name']:14s} ts={e['ts']:5.1f} exp={e['args']['a0']}")
    # Show tiles starting right at b..b+5
    st = sorted([e for e in g_tiles if b-3 <= e["ts"] <= b+5], key=lambda x: x["ts"])
    seen = []
    for e in st:
        k = (e["name"], e["args"]["a0"])
        if k not in seen: seen.append(k)
        if len(seen) >= 4: break
    print(f"    Woke up with: {seen}")

print("\n=== 3. Top 10 longest individual AIC gaps in 12_rank0 ===")
by_tid = {}
for e in g_tiles:
    by_tid.setdefault(e["tid"], []).append(e)
gaps = []
for tid, lst in by_tid.items():
    lst.sort(key=lambda x: x["ts"])
    for i in range(len(lst)-1):
        t0 = lst[i]["ts"] + lst[i]["dur"]
        t1 = lst[i+1]["ts"]
        if t1 - t0 >= 15.0:
            gaps.append((round(t1-t0,1), tid, round(t0,1), round(t1,1),
                         f"{lst[i]['name']}(b{lst[i]['args']['a0']})", f"{lst[i+1]['name']}(b{lst[i+1]['args']['a0']})"))
gaps.sort(reverse=True)
for row in gaps[:12]:
    print(f"  dur={row[0]:5.1f}us  AIC={row[1]:2d}  [{row[2]:5.1f}..{row[3]:5.1f}]  {row[4]} -> {row[5]}")

# Also check Shared chain [0..160us] in 12!
print("\n=== 4. Shared blocks [0..7] chain in 12_rank0 ===")
for sl in range(8):
    g1 = [e for e in g_tiles if e["name"]=="SharedGMM1" and e["args"]["a0"]==sl]
    g2 = [e for e in g_tiles if e["name"]=="SharedGMM2" and e["args"]["a0"]==sl]
    ss = [e for e in evs if e.get("name")=="S_Slice" and e["args"]["a0"]==sl]
    print(f"  blk={sl}: Sh1=[{min(e['ts'] for e in g1):.1f}..{max(e['ts']+e['dur'] for e in g1):.1f}] | S=[{min(e['ts'] for e in ss):.1f}..{max(e['ts']+e['dur'] for e in ss):.1f}] | Sh2=[{min(e['ts'] for e in g2):.1f}..{max(e['ts']+e['dur'] for e in g2):.1f}]")
RPY
true"""

p = subprocess.run(
    [sys.executable, MA, "exec", "--input", JOB, "--workers", "worker-0", "--timeout", "60", "--json", "--cmd", remote_py],
    capture_output=True, text=True, timeout=80
)
j = json.loads(p.stdout)
print(j["workers"][0]["stdout"].strip())
