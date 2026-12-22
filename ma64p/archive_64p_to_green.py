import json
import os
import subprocess
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")
RUN_SUM = "/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/20261222_092028_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923/summary"
DST_ROOT = r"D:\project\moegaMoePod\测试结果\优化记录"
KEY = r"C:\Users\d00943142\.ssh\public_huabei3_fp8.pem"
ENTRY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = "31811"

CASES = [
    ("08_ep64_bs1024_L6_F1_16W16D16S16C_opt23", "08_20261222_full5-opt23-swiglu_ep64_bs1024_L6_F1_32G16W16D16S16C"),
    ("09_ep64_bs1024_L6_F1_12W16D8S28C_opt23",  "09_20261222_full5-opt23-tradeoff_ep64_bs1024_L6_F1_32G12W16D8S28C"),
    ("10_ep64_bs1024_L6_F0_16W16D16S16C_opt23", "10_20261222_full5-opt23-swiglu_ep64_bs1024_L6_F0_32G16W16D16S16C"),
    ("11_ep64_bs1024_L6_F0_12W16D8S28C_opt23",  "11_20261222_full5-opt23-tradeoff_ep64_bs1024_L6_F0_32G12W16D8S28C"),
]

# 1. Analyze SwiGLU + W + G details on worker-0 directly (fast!) and create a tar.xz on worker-0
remote_script = f"""python3 - <<'RPY'
import json, os, glob, statistics, tarfile

src_root = "{RUN_SUM}"
cases = {json.dumps([c[0] for c in CASES])}
stats = {{}}

tar_path = "/tmp/ep64_08_11_traces.tar.xz"
with tarfile.open(tar_path, "w:xz") as tf:
    for c in cases:
        d = os.path.join(src_root, c)
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            fp = os.path.join(d, fn)
            if os.path.isfile(fp):
                tf.add(fp, arcname=f"{{c}}/{{fn}}")
        # Analyze rank0 trace
        r0_path = os.path.join(d, "chrome_trace_rank0_rank0.json")
        if os.path.isfile(r0_path):
            evs = json.load(open(r0_path))["traceEvents"]
            s_evs = [e for e in evs if e.get("cat") == "S" and e.get("ph") == "X"]
            w_evs = [e for e in evs if e.get("cat") == "W" and e.get("tid") == 0 and e.get("ph") == "X"]
            g_fix = [e["dur"] for e in evs if e.get("name") == "FixSync"]
            g_g1 = [e["dur"] for e in evs if e.get("name") == "GMM1"]
            g_g2 = [e["dur"] for e in evs if e.get("name") == "GMM2"]
            g_sh = [e["dur"] for e in evs if e.get("name") == "Shared"]
            s_by = {{}}
            for e in s_evs:
                s_by.setdefault(e["name"], []).append(e["dur"])
            w_by = {{}}
            for e in w_evs:
                w_by.setdefault(e["name"], []).append(e["dur"])
            stats[c] = {{
                "total_evs": len(evs),
                "S_evs": len(s_evs),
                "S_slice_mean": round(statistics.mean(s_by.get("S_Slice", [0])), 2),
                "S_waitgu_sum_div_ns": round(sum(s_by.get("S_WaitGU", [])) / max(1, len(set(e["tid"] for e in s_evs))), 1),
                "S_retire_mean": round(statistics.mean(s_by.get("S_RetirePub", [0])), 2),
                "W1_exp_mean": round(statistics.mean(w_by.get("W1_Expand", [0])), 2),
                "W2_exp_mean": round(statistics.mean(w_by.get("W2_Expand", [0])), 2),
                "W_bar_mean": round(statistics.mean(w_by.get("W_BarrierWait", [0])), 2),
                "W_waitfree_sum": round(sum(w_by.get("W_WaitWFree", [])), 1),
                "G_fix_mean": round(statistics.mean(g_fix) if g_fix else 0, 2),
                "G_gmm1_mean": round(statistics.mean(g_g1) if g_g1 else 0, 2),
                "G_gmm2_mean": round(statistics.mean(g_g2) if g_g2 else 0, 2),
                "G_sh_cnt": len(g_sh),
            }}
print("TAR_SIZE=" + str(os.path.getsize(tar_path)))
print("STATS_JSON=" + json.dumps(stats))
RPY
"""

p = subprocess.run(
    [sys.executable, MA, "exec", "--input", JOB, "--workers", "worker-0", "--timeout", "120", "--json", "--cmd", remote_script],
    capture_output=True, text=True, timeout=150
)
j = json.loads(p.stdout)
w0_out = j["workers"][0]["stdout"]
stats = {}
tar_size = 0
for line in w0_out.splitlines():
    if line.startswith("TAR_SIZE="):
        tar_size = int(line.split("=", 1)[1])
    elif line.startswith("STATS_JSON="):
        stats = json.loads(line.split("=", 1)[1])

# 2. Pull /tmp/ep64_08_11_traces.tar.xz from worker-1 (via ProxyCommand) or base64 via worker-0 stdout (immune to banner!)
# Using ProxyCommand through entry -> worker-0's 10.129.108.192:30062 skips entry banner completely!
local_tar = os.path.join(DST_ROOT, "_ep64_08_11_traces.tar.xz")
os.makedirs(DST_ROOT, exist_ok=True)
proxy_cmd = f'ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -i "{KEY}" -p {ENTRY_PORT} -W %h:%p root@{ENTRY_HOST}'
scp_cmd = [
    "scp", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
    "-o", f"ProxyCommand={proxy_cmd}", "-i", KEY, "-P", "30062",
    "root@10.129.108.192:/tmp/ep64_08_11_traces.tar.xz", local_tar
]
sp = subprocess.run(scp_cmd, capture_output=True, text=True, timeout=120)
pulled = (sp.returncode == 0 and os.path.isfile(local_tar))

delivered_files = 0
if pulled:
    with tarfile.open(local_tar, "r:xz") as tf:
        for src_name, dst_dir in CASES:
            full_dst = os.path.join(DST_ROOT, dst_dir)
            os.makedirs(full_dst, exist_ok=True)
            for m in tf.getmembers():
                if not m.isfile():
                    continue
                if m.name.startswith(src_name + "/"):
                    base = os.path.basename(m.name)
                    if base.startswith("chrome_trace_") and base.endswith(".json"):
                        tag = src_name.split("_", 1)[1]
                        out_name = base[:-5] + f"_{tag}.json"
                    else:
                        out_name = base
                    with tf.extractfile(m) as rf, open(os.path.join(full_dst, out_name), "wb") as wf:
                        wf.write(rf.read())
                    delivered_files += 1
    os.remove(local_tar)

# Append 08..11 rows into green INDEX.md if present
idx_path = os.path.join(DST_ROOT, "INDEX.md")
if os.path.isfile(idx_path):
    txt = open(idx_path, encoding="utf-8").read()
    add_rows = [
        "| **08** | **`08_20261222_full5-opt23-swiglu_ep64_bs1024_L6_F1_32G16W16D16S16C`** | **EP64, BS1024, L6, F1, opt23+S6** | **1828.9** *(max 1849)* | 431.2 | **700.0** | **811.4 / 589.9** *(对比主干870/683: -59/-93)* | — | — | **64P 实测：`--gmm-opt 23` 使 `G_busy` 降 93us、`G_end` 降 59us，双 epoch `0.003891 PASS`** |",
        "| **09** | **`09_20261222_full5-opt23-tradeoff_ep64_bs1024_L6_F1_32G12W16D8S28C`** | **EP64, BS1024, L6, F1, 12W16D8S28C** | **1651.9** *(max 1663)* | 427.4 | 882.4 | 944.1 / 604.7 | — | — | **64P `F=1` 省核给 Combine 降 `199 us (-10.8%)`！同时定位 `12W` 导致 `W_end` 涨 182us** |",
        "| **10** | **`10_20261222_full5-opt23-swiglu_ep64_bs1024_L6_F0_32G16W16D16S16C`** | **EP64, BS1024, L6, F0, opt23+S6** | **1630.2** *(max 1649)* | 413.3 | **669.0** | **776.4 / 499.7** | — | — | **64P `F=0` 全 5 池含 SwiGLU 打点，`G_end=776us`、`S_util=27.8%`，双 epoch `PASS`** |",
        "| **11** | **`11_20261222_full5-opt23-tradeoff_ep64_bs1024_L6_F0_32G12W16D8S28C`** | **EP64, BS1024, L6, F0, 12W16D8S28C** | **1576.0** *(max 1612)* | 408.3 | 848.3 | 910.0 / 508.8 | — | — | **64P `F=0` 省核给 Combine 降 `54 us`，`gap_c_reduce` 从 `139.6→86.4 us`** |",
    ]
    if "| **08** |" not in txt:
        marker = "\n## 完整消融对照表"
        block = "\n".join(add_rows) + "\n"
        if marker in txt:
            txt = txt.replace(marker, "\n" + block + marker, 1)
        else:
            txt = txt.rstrip() + "\n" + block
        open(idx_path, "w", encoding="utf-8").write(txt)

dirs = sorted(d for d in os.listdir(DST_ROOT) if os.path.isdir(os.path.join(DST_ROOT, d)))
print(json.dumps({
    "tar_size": tar_size,
    "pulled": pulled,
    "scp_err": sp.stderr[-400:] if not pulled else "",
    "delivered_files": delivered_files,
    "dirs": dirs,
    "stats": stats,
}, ensure_ascii=False))
