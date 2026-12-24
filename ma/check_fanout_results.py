#!/usr/bin/env python3
"""Read-only check: count local Bridge processes on green + check/collect *_p2p_fanout_bw results and worker-1 procs."""
import json, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw


def count_green_bridges():
    try:
        # Windows PowerShell read-only count of bridge/node/python processes matching cross-zone bridge
        ps_cmd = (
            "Get-CimInstance Win32_Process | "
            "Where-Object { $_.CommandLine -match 'bridge|start-bridge' -and $_.CommandLine -notmatch 'Get-CimInstance' } | "
            "Select-Object ProcessId, Name | ConvertTo-Json -Compress"
        )
        p = subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
        txt = (p.stdout or "").strip()
        if not txt:
            return []
        obj = json.loads(txt)
        return obj if isinstance(obj, list) else [obj]
    except Exception as exc:
        return [{"err": str(exc)[:120]}]


def main():
    bridges = count_green_bridges()
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"

    remote_py = r"""
import glob, json, os, subprocess
USER = "d00943142"
runs = sorted(glob.glob(f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/*_p2p_fanout_bw"))
latest = runs[-1] if runs else None
rows = []
tags = []
if latest and os.path.isdir(f"{latest}/nodes/worker-0/results"):
    tags = sorted(os.listdir(f"{latest}/nodes/worker-0/results"))
    for tag in tags:
        topo = "dual_pod" if tag.startswith("dp_") else "same_pod"
        st = "st1" if tag.endswith("st1") else "st0"
        out_dir = f"{latest}/nodes/worker-0/results/{tag}"
        for p in sorted(glob.glob(f"{out_dir}/*/result.json")):
            d = json.load(open(p))
            if d.get("passed") is False:
                continue
            c = d["case"]
            bw = d.get("bandwidth_gb_s_per_rank") or {}
            pb = d.get("profile_breakdown_us") or {}
            kernel_us = (pb.get("kernel_us") or {}).get("p50") or d["slowest_rank_us"]["p50"]
            clos_bw = (bw.get("clos") or {}).get("p50") or 0.0
            six_us = (pb.get("six_us") or {}).get("p50") or 0.0
            two_us = (pb.get("two_us") or {}).get("p50") or 0.0
            six_b = sum(r.get("clos_six_bytes", 0) for r in (d.get("rank_ledger") or [])) / max(1, d.get("world", 16))
            two_b = sum(r.get("clos_two_bytes", 0) for r in (d.get("rank_ledger") or [])) / max(1, d.get("world", 16))
            six_bw = (six_b / (1000.0 * six_us)) if six_us > 0 else 0.0
            two_bw = (two_b / (1000.0 * two_us)) if two_us > 0 else 0.0
            rows.append(
                f"{topo},{st},{c['group_mode']},{c['row_bytes']},"
                f"{kernel_us:.2f},{clos_bw:.3f},{six_bw:.3f},{two_bw:.3f}"
            )
p = subprocess.run("ps -ef | grep -E 'urma_bench|run_dispatch' | grep -v grep | wc -l", shell=True, capture_output=True, text=True)
active = int((p.stdout or "0").strip() or 0)
print("__MA_JSON__" + json.dumps({"latest": latest, "tags": tags, "active": active, "cnt": len(rows), "rows": rows}))
"""
    rep = mw.run_entry_python(parsed["entry"], key_file, remote_py, timeout=45, ssh_bin=ssh_bin)

    # Also check what is running on worker-1 right now (read-only)
    w1 = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd="python3 -c 'import os,subprocess; p=subprocess.run(\"npu-smi info 2>/dev/null | awk \\x27/Process id/{f=1;next} f && /^\\\\| [0-9]/{print $4}\\x27\",shell=True,capture_output=True,text=True); pids=sorted(set(int(x) for x in p.stdout.split() if x.isdigit())); print([(pid, open(f\"/proc/{pid}/cmdline\",\"rb\").read().replace(b\"\\x00\",b\" \").decode(\"utf-8\",\"replace\")[:80]) for pid in pids if os.path.exists(f\"/proc/{pid}/cmdline\")][:4])'",
        selected_workers=["worker-1"], timeout=45,
    )
    w1_out = (w1["workers"][0].get("stdout") or "").strip() if w1.get("workers") else ""
    print("BRIDGES=" + json.dumps(bridges, ensure_ascii=False))
    print("W1_NPU=" + w1_out[:300])
    print(f"LATEST={rep.get('latest')} ACTIVE={rep.get('active')} CNT={rep.get('cnt')} TAGS={rep.get('tags')}")
    print("HEADER=topo,st,mode,rb,kernel_us,clos_bw,six_bw,two_bw")
    for r in (rep.get("rows") or []):
        print(r)


if __name__ == "__main__":
    main()
