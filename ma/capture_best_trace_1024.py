#!/usr/bin/env python3
"""Capture T=1024 PhaseTrace for the best 64P config (out_fm_first_rcq0) and analyze it in detail."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import sys
import time

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as ma  # noqa: E402
import run_bench_64p as rb  # noqa: E402

TRACE_CASES = [
    {"name": "out_fm_first_rcq0", "order": "out_fm_first", "rcq": 0, "tcp_port": 29860, "domain": 46},
]


def make_trace_cmd(node: dict, case: dict) -> str:
    node_rank = node["node_rank"]
    trace_dir = f"{rb.RUN_ROOT}/{case['name']}"
    log_dir = f"/tmp/tilexr/admin/logs/trace1024_{case['name']}"
    sh = f"""set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export TILEXR_COMM_ID={rb.MASTER_IP}:29600
export TILEXR_ENABLE_IPC=1
export TILEXR_ENABLE_CREDIT_IPC=0
export TILEXR_ENABLE_RDMA=0
export TILEXR_ENABLE_SDMA=0
export LD_LIBRARY_PATH="$ASCEND_HOME_PATH/lib64:{rb.TXR_PREFIX}/lib64:${{LD_LIBRARY_PATH:-}}"
export ASCEND_CACHE_PATH=/tmp/tilexr/admin/jit_cache
export ASCEND_PROCESS_LOG_PATH=/tmp/tilexr/admin/plog
mkdir -p "{log_dir}" "{trace_dir}" /tmp/tilexr/admin/jit_cache /tmp/tilexr/admin/plog
pids=()
for d in 0 1 2 3 4 5 6 7; do
  r=$(( {node_rank} * 8 + d ))
  "{rb.BUILD_DIR}/dispatch_multirank_host" \
    "{rb.BUILD_DIR}/dispatch_snapshot.o" \
    {rb.MASTER_IP} {case['tcp_port']} 64 "$r" "$d" 32 1024 \
    --backend urma --intra-node urma \
    --tilexr-prefix "{rb.TXR_PREFIX}" \
    --tilexr-domain {case['domain']} \
    --split32 1 --send-order {case['order']} --rank-cq {case['rcq']} \
    --clock-align 1 --clock-align-lead-us 50000 \
    --phase trace --t-list 1024 \
    --trace-dir "{trace_dir}" \
    > "{log_dir}/rank_${{r}}.out" 2> "{log_dir}/rank_${{r}}.err" &
  pids+=($!)
done
fail=0
for i in 0 1 2 3 4 5 6 7; do
  if ! wait "${{pids[$i]}}"; then
    fail=1
  fi
done
if [ "{node_rank}" -eq 0 ]; then
  cat "{log_dir}/rank_0.out" || true
fi
exit $fail
"""
    b = base64.b64encode(sh.encode("utf-8")).decode("ascii")
    return f"python3 -c 'import base64,subprocess,sys; s=base64.b64decode(\"{b}\").decode(); r=subprocess.run([\"bash\",\"-c\",s]); sys.exit(r.returncode)'"


def deep_analyze_trace(key_file: Path, ssh_bin: str, trace_path: str) -> dict:
    py = f"""
import json, pathlib
p = pathlib.Path({trace_path!r})
if not p.is_file():
    print("__DEEP__" + json.dumps({{"exists": False, "path": str(p)}}))
else:
    data = json.loads(p.read_text(encoding="utf-8"))
    events = data.get("traceEvents", data if isinstance(data, list) else [])
    by_name = {{}}
    by_worker = {{}}
    doorbells = []
    plans = []
    xreadys = []
    for ev in events:
        if ev.get("ph") not in ("X", "i", "I"):
            continue
        name = ev.get("name", "")
        ts = float(ev.get("ts", 0.0))
        dur = float(ev.get("dur", 0.0))
        tid = int(ev.get("tid", -1))
        st = by_name.setdefault(name, {{"cnt": 0, "first_us": 1e18, "last_end_us": 0.0, "sum_dur": 0.0, "max_dur": 0.0}})
        st["cnt"] += 1
        if ts < st["first_us"]: st["first_us"] = ts
        if ts + dur > st["last_end_us"]: st["last_end_us"] = ts + dur
        st["sum_dur"] += dur
        if dur > st["max_dur"]: st["max_dur"] = dur

        w = by_worker.setdefault(tid, {{"cnt": 0, "first_us": 1e18, "last_end_us": 0.0, "events": {{}}}})
        w["cnt"] += 1
        if ts < w["first_us"]: w["first_us"] = ts
        if ts + dur > w["last_end_us"]: w["last_end_us"] = ts + dur
        w["events"][name] = w["events"].get(name, 0) + 1

        if "SendDoorbell" in name:
            doorbells.append((ts, dur, tid, ev.get("args", {{}})))
        elif "RecvPlanEmit" in name:
            plans.append((ts, dur, tid, ev.get("args", {{}})))
        elif "XReady" in name:
            xreadys.append((ts, tid, ev.get("args", {{}})))

    doorbells.sort()
    plans.sort()
    xreadys.sort()

    ev_sum = {{
        k: {{
            "cnt": v["cnt"],
            "first_us": round(v["first_us"], 2),
            "last_end_us": round(v["last_end_us"], 2),
            "mean_dur_us": round(v["sum_dur"] / max(1, v["cnt"]), 2),
            "max_dur_us": round(v["max_dur"], 2),
        }}
        for k, v in sorted(by_name.items())
    }}

    # Compact per-role worker summary
    tx_workers = []
    rx_owners = []
    rx_helpers = []
    for tid in sorted(by_worker):
        w = by_worker[tid]
        item = {{"w": tid, "cnt": w["cnt"], "first_us": round(w["first_us"], 2), "last_us": round(w["last_end_us"], 2), "ev": w["events"]}}
        if 0 <= tid < 16:
            tx_workers.append(item)
        elif 16 <= tid < 22:
            rx_owners.append(item)
        elif tid >= 22:
            rx_helpers.append(item)

    out = {{
        "exists": True,
        "path": str(p),
        "bytes": p.stat().st_size,
        "total_events": len(events),
        "event_stats": ev_sum,
        "tx_doorbell_first_8": [{{"ts": round(t, 2), "dur": round(d, 2), "w": w, "args": a}} for t, d, w, a in doorbells[:8]],
        "tx_doorbell_last_6": [{{"ts": round(t, 2), "dur": round(d, 2), "w": w, "args": a}} for t, d, w, a in doorbells[-6:]],
        "rx_plan_first_8": [{{"ts": round(t, 2), "dur": round(d, 2), "w": w}} for t, d, w, _ in plans[:8]],
        "rx_plan_last_6": [{{"ts": round(t, 2), "dur": round(d, 2), "w": w}} for t, d, w, _ in plans[-6:]],
        "rx_xready_first_8": [{{"ts": round(t, 2), "w": w}} for t, w, _ in xreadys[:8]],
        "rx_xready_last_6": [{{"ts": round(t, 2), "w": w}} for t, w, _ in xreadys[-6:]],
        "tx_workers_sample": [tx_workers[0], tx_workers[7], tx_workers[8], tx_workers[12], tx_workers[15]] if len(tx_workers) == 16 else tx_workers[:6],
        "rx_owners": rx_owners,
        "rx_helpers_sample": rx_helpers[:4],
    }}
    print("__DEEP__" + json.dumps(out, ensure_ascii=False))
"""
    rc, out, err = rb.ssh_run_node(rb.NODES[0], key_file, ssh_bin, rb.b64_py(py), 30)
    idx = out.find("__DEEP__")
    if rc == 0 and idx >= 0:
        return json.loads(out[idx + 8:].splitlines()[0])
    return {"exists": False, "rc": rc, "err": err[-300:]}


def main() -> int:
    ssh_bin = ma.find_openssh_tool("ssh") or "ssh"
    key_file = ma.find_private_key(rb.KEY_PAIR, [Path.home() / ".ssh", Path.home(), Path.cwd()])
    poll_info = rb.poll_until_idle(key_file, ssh_bin, max_wait_s=600)
    if not poll_info.get("ready"):
        print(rb.clean_text(json.dumps({"status": "POLL_TIMEOUT", "poll": poll_info}, indent=2)))
        return 0

    case = TRACE_CASES[0]
    trace_out = ""
    ok = False
    deep = None
    try:
        with ThreadPoolExecutor(max_workers=len(rb.NODES)) as ex:
            res = list(ex.map(
                lambda n: (n["name"], rb.ssh_run_node(n, key_file, ssh_bin, make_trace_cmd(n, case), 180)),
                rb.NODES,
            ))
        ok = all(rc == 0 for _, (rc, _, _) in res)
        for name, (rc, out, err) in res:
            if name == "worker-0":
                trace_out = out
        if ok:
            deep = deep_analyze_trace(key_file, ssh_bin, f"{rb.RUN_ROOT}/{case['name']}/T1024_rank0000_trace.json")
    finally:
        rb.cleanup_stragglers(key_file, ssh_bin)
        keepalive = rb.restart_train_keepalive(key_file, ssh_bin)

    summary_lines = [
        ln.strip() for ln in trace_out.splitlines()
        if any(k in ln for k in ("[MULTIRANK-", "[DISPATCH-TRACE]", "TTFB(us):", "First", "FusedRoute", "SendDoorbell", "PoolBarrier", "DEndPublish", "RecvPlan", "RecvExpert", "RecvPayload", "RecvXReady", "RouteReady"))
    ]
    out = {
        "ok": ok,
        "poll": poll_info,
        "rank0_summary": summary_lines[:40],
        "deep_trace": deep,
        "keepalive_train": keepalive,
    }
    print(rb.clean_text(json.dumps(out, ensure_ascii=False, indent=2)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
