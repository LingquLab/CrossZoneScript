#!/usr/bin/env python3
"""Read-only check of hidden_ramp_bs1024 run status, collected results, and train.py status on worker-0..11."""
import base64, glob, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

USER = "d00943142"
TRAIN_PY = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py"
ALL_12 = [f"worker-{i}" for i in range(12)]

PROBE_PY = f"""
import glob, json, os, subprocess
USER = {USER!r}
TRAIN_PY = {TRAIN_PY!r}
runs = sorted(glob.glob(f"/mnt/sfsturbo/tilexr/workspaces/{{USER}}/runs/*_hidden_ramp_bs1024"))
latest = runs[-1] if runs else None
out = {{"latest_run": latest, "sp_cnt": 0, "dp_cnt": 0, "csv": [], "active_bench": [], "train_cnt": 0, "sp_tail": "", "dp_tail": ""}}
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    try:
        raw = open(f"/proc/{{s}}/cmdline", "rb").read()
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]
        cmd = " ".join(argv)
        if TRAIN_PY in cmd:
            out["train_cnt"] += 1
        elif any(k in cmd for k in ("urma_bench", "run_dispatch.py", "hidden_ramp")):
            out["active_bench"].append({{"pid": int(s), "cmd": cmd[:120]}})
    except Exception:
        pass
if latest:
    for topo in ("single_pod", "dual_pod"):
        root = f"{{latest}}/nodes/worker-0/results/{{topo}}"
        files = sorted(glob.glob(root + "/*/result.json"))
        if topo == "single_pod":
            out["sp_cnt"] = len(files)
        else:
            out["dp_cnt"] = len(files)
        for p in files:
            d = json.load(open(p))
            c = d["case"]
            bw = d["bandwidth_gb_s_per_rank"]
            us = d["slowest_rank_us"]
            pb = d.get("profile_breakdown_us") or {{}}
            def pv(k): return (pb.get(k) or {{}}).get("p50", 0.0)
            out["csv"].append(
                f"{{topo}},{{c['six']}}:{{c['two']}},{{c['group_mode']}},{{c['row_bytes']}},"
                f"{{us['p50']:.2f}},{{bw['total']['p50']:.3f}},{{bw.get('clos',{{}}).get('p50',0.0):.3f}},"
                f"{{pv('six_us'):.2f}},{{pv('two_us'):.2f}},{{pv('mesh_us'):.2f}},"
                f"{{pv('p0_drain_us'):.2f}},{{pv('p1_drain_us'):.2f}}"
            )
    for key, topo in (("sp_tail", "single_pod"), ("dp_tail", "dual_pod")):
        lp = f"/tmp/tilexr/{{USER}}/ma-job-4f641ec7-305a-4eee-9f78-2b663351d044/{{topo}}/runner.log"
        if os.path.isfile(lp):
            out[key] = open(lp, encoding="utf-8", errors="replace").read()[-400:]
print("__MA_JSON__" + json.dumps(out, ensure_ascii=False))
"""


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"

    report = mw.run_entry_python(parsed["entry"], key_file, PROBE_PY, timeout=60, ssh_bin=ssh_bin)
    conn = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd="ps -ef | grep -E 'train\\.py|urma_bench|run_dispatch' | grep -v grep | wc -l; ps -ef | grep 'train\\.py' | grep -v grep | wc -l",
        selected_workers=ALL_12, timeout=60,
    )
    wstat = []
    for w in conn.get("workers", []):
        lines = [x.strip() for x in (w.get("stdout") or "").splitlines() if x.strip()]
        wstat.append(f"{w['name']}:all={lines[0] if len(lines)>0 else '?'}/train={lines[1] if len(lines)>1 else '?'}")
    print("WORKERS=" + " ".join(wstat))
    print(f"LATEST={report.get('latest_run')} SP_CNT={report.get('sp_cnt')} DP_CNT={report.get('dp_cnt')} ACTIVE={len(report.get('active_bench') or [])}")
    if report.get("active_bench"):
        print("ACTIVE_PROCS=" + json.dumps(report["active_bench"], ensure_ascii=False))
    if report.get("sp_tail"):
        print("SP_TAIL=" + report["sp_tail"].replace("\n", " | "))
    if report.get("dp_tail"):
        print("DP_TAIL=" + report["dp_tail"].replace("\n", " | "))
    print("HEADER=topo,qps,mode,rb,kernel_us,tot_bw,clos_bw,six_us,two_us,mesh_us,p0_drn,p1_drn")
    for row in (report.get("csv") or []):
        print(row)


if __name__ == "__main__":
    main()
