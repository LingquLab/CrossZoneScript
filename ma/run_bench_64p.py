#!/usr/bin/env python3
"""Poll 8 ModelArts workers (worker-0..3 + worker-8..11) every 5s until idle/train.py-only,
run 64P Split32 Dispatch A/B benchmarks (T=1024, warmup=10, iters=20) + PhaseTrace,
analyze best trace, and relaunch train.py keepalive."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import subprocess
import sys
import time

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as ma  # noqa: E402

ENTRY = {
    "user": "root",
    "host": "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com",
    "port": 32557,
}
KEY_PAIR = "public_huabei3_fp8"

NODES = [
    {"name": "worker-0", "ip": "10.129.108.50", "port": 30106, "node_rank": 0},
    {"name": "worker-1", "ip": "10.129.105.223", "port": 30107, "node_rank": 1},
    {"name": "worker-2", "ip": "10.129.111.243", "port": 30114, "node_rank": 2},
    {"name": "worker-3", "ip": "10.129.104.160", "port": 30115, "node_rank": 3},
    {"name": "worker-8", "ip": "10.129.110.103", "port": 30120, "node_rank": 4},
    {"name": "worker-9", "ip": "10.129.104.218", "port": 30121, "node_rank": 5},
    {"name": "worker-10", "ip": "10.129.105.49", "port": 30108, "node_rank": 6},
    {"name": "worker-11", "ip": "10.129.108.117", "port": 30109, "node_rank": 7},
]

MASTER_IP = "10.129.108.50"
BUILD_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/builds/dispatch-split32-0c6e6b5"
TXR_PREFIX = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr-rx64p"
RUN_ROOT = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/split32_64p_0c6e6b5"
TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"

CASES = [
    {"name": "out_fm_first_rcq1", "order": "out_fm_first", "rcq": 1, "tcp_port": 29810, "domain": 41},
    {"name": "out_fm_first_rcq0", "order": "out_fm_first", "rcq": 0, "tcp_port": 29820, "domain": 42},
    {"name": "in_first_rcq1", "order": "in_first", "rcq": 1, "tcp_port": 29830, "domain": 43},
    {"name": "in_first_rcq0", "order": "in_first", "rcq": 0, "tcp_port": 29840, "domain": 44},
]


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def ssh_run_node(node: dict, key_file: Path, ssh_bin: str, cmd: str, timeout: int = 60) -> tuple[int, str, str]:
    proxy_cmd = (
        f'"{ssh_bin}" -i "{key_file}" -p {ENTRY["port"]} '
        f'-o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
        f'-o ConnectTimeout=12 -W %h:%p {ENTRY["user"]}@{ENTRY["host"]}'
    )
    argv = [
        ssh_bin,
        "-i", str(key_file),
        "-p", str(node["port"]),
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ConnectTimeout=12",
        "-o", "LogLevel=ERROR",
        "-o", f"ProxyCommand={proxy_cmd}",
        f"root@{node['ip']}",
        cmd,
    ]
    try:
        p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return 124, out, err + "\nTIMEOUT"


def b64_py(py_src: str) -> str:
    b = base64.b64encode(py_src.encode("utf-8")).decode("ascii")
    return f"python3 -c 'import base64; exec(base64.b64decode(\"{b}\").decode())'"


CHECK_IDLE_PY = r"""
import json, subprocess

p = subprocess.run("npu-smi info", shell=True, capture_output=True, text=True, timeout=15)
pids = []
in_proc = False
for line in p.stdout.splitlines():
    if "Process id" in line:
        in_proc = True
        continue
    if in_proc:
        s = line.strip()
        if not s or s.startswith("+") or s.startswith("=") or "No running processes" in s:
            continue
        parts = [x.strip() for x in s.split("|") if x.strip()]
        if len(parts) >= 3 and parts[1].isdigit():
            pids.append((parts[1], parts[2]))

non_train = []
has_train = False
for pid, pname in pids:
    cp = subprocess.run(f"ps -p {pid} -o args=", shell=True, capture_output=True, text=True, timeout=5)
    cmd = cp.stdout.strip()
    if "train.py" in cmd:
        has_train = True
    else:
        non_train.append(f"{pid}:{pname}:{cmd[:60]}")

print("__IDLE__" + json.dumps({"idle": len(non_train) == 0, "has_train": has_train, "non_train": non_train[:4]}))
"""


def poll_until_idle(key_file: Path, ssh_bin: str, max_wait_s: int = 600) -> dict:
    t0 = time.monotonic()
    polls = 0
    while True:
        polls += 1
        cmd = b64_py(CHECK_IDLE_PY)
        with ThreadPoolExecutor(max_workers=len(NODES)) as ex:
            results = list(ex.map(lambda n: (n["name"], ssh_run_node(n, key_file, ssh_bin, cmd, 30)), NODES))
        blockers = []
        any_train = False
        for name, (rc, out, err) in results:
            idx = out.find("__IDLE__")
            if rc != 0 or idx < 0:
                blockers.append(f"{name}:probe_rc={rc}")
                continue
            info = json.loads(out[idx + 8:].splitlines()[0])
            if info.get("has_train"):
                any_train = True
            if not info.get("idle"):
                blockers.append(f"{name}:{info.get('non_train')}")
        if not blockers:
            if any_train:
                kill_cmd = "pkill -9 -f 'train\\.py' >/dev/null 2>&1 || true; sleep 2"
                with ThreadPoolExecutor(max_workers=len(NODES)) as ex:
                    list(ex.map(lambda n: ssh_run_node(n, key_file, ssh_bin, kill_cmd, 25), NODES))
            return {"ready": True, "polls": polls, "waited_s": round(time.monotonic() - t0, 1), "killed_train": any_train}
        if time.monotonic() - t0 >= max_wait_s:
            return {"ready": False, "polls": polls, "waited_s": round(time.monotonic() - t0, 1), "blockers": blockers}
        time.sleep(5)


def make_node_launch_cmd(node: dict, case: dict) -> str:
    node_rank = node["node_rank"]
    trace_dir = f"{RUN_ROOT}/{case['name']}"
    log_dir = f"/tmp/tilexr/admin/logs/{case['name']}"
    sh = f"""set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export TILEXR_COMM_ID={MASTER_IP}:29600
export TILEXR_ENABLE_IPC=1
export TILEXR_ENABLE_CREDIT_IPC=0
export TILEXR_ENABLE_RDMA=0
export TILEXR_ENABLE_SDMA=0
export LD_LIBRARY_PATH="$ASCEND_HOME_PATH/lib64:{TXR_PREFIX}/lib64:${{LD_LIBRARY_PATH:-}}"
export ASCEND_CACHE_PATH=/tmp/tilexr/admin/jit_cache
export ASCEND_PROCESS_LOG_PATH=/tmp/tilexr/admin/plog
mkdir -p "{log_dir}" "{trace_dir}" /tmp/tilexr/admin/jit_cache /tmp/tilexr/admin/plog
pids=()
for d in 0 1 2 3 4 5 6 7; do
  r=$(( {node_rank} * 8 + d ))
  "{BUILD_DIR}/dispatch_multirank_host" \
    "{BUILD_DIR}/dispatch_snapshot.o" \
    {MASTER_IP} {case['tcp_port']} 64 "$r" "$d" 32 1024 \
    --backend urma --intra-node urma \
    --tilexr-prefix "{TXR_PREFIX}" \
    --tilexr-domain {case['domain']} \
    --split32 1 --send-order {case['order']} --rank-cq {case['rcq']} \
    --clock-align 1 --clock-align-lead-us 50000 \
    --phase all --t-list 1024 --warmup 10 --iters 20 \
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
  echo "===RANK0_OUT==="
  cat "{log_dir}/rank_0.out" || true
  if [ "$fail" -ne 0 ]; then
    echo "===RANK0_ERR==="
    tail -n 30 "{log_dir}/rank_0.err" || true
  fi
fi
if [ "$fail" -ne 0 ]; then
  for d in 0 1 2 3 4 5 6 7; do
    r=$(( {node_rank} * 8 + d ))
    if [ -s "{log_dir}/rank_${{r}}.err" ]; then
      echo "===ERR_R${{r}}==="
      tail -n 20 "{log_dir}/rank_${{r}}.err"
      break
    fi
  done
fi
exit $fail
"""
    b = base64.b64encode(sh.encode("utf-8")).decode("ascii")
    return f"python3 -c 'import base64,subprocess,sys; s=base64.b64decode(\"{b}\").decode(); r=subprocess.run([\"bash\",\"-c\",s]); sys.exit(r.returncode)'"


def cleanup_stragglers(key_file: Path, ssh_bin: str) -> None:
    cmd = "pkill -9 -f dispatch_multirank_host >/dev/null 2>&1 || true"
    with ThreadPoolExecutor(max_workers=len(NODES)) as ex:
        list(ex.map(lambda n: ssh_run_node(n, key_file, ssh_bin, cmd, 20), NODES))


def restart_train_keepalive(key_file: Path, ssh_bin: str) -> list[dict]:
    sh = f"""set -euo pipefail
cd "{TRAIN_DIR}"
PY=/home/ma-user/anaconda/bin/python
[ -x "$PY" ] || PY=$(which python3)
for r in 0 1 2 3 4 5 6 7; do
  nohup "$PY" train.py "$r" 3600 > "rank${{r}}.log" 2>&1 </dev/null &
done
sleep 2
cnt=$(pgrep -fc 'train\\.py' || true)
echo "TRAIN_ALIVE=$cnt"
"""
    b = base64.b64encode(sh.encode("utf-8")).decode("ascii")
    cmd = f"python3 -c 'import base64,subprocess,sys; s=base64.b64decode(\"{b}\").decode(); r=subprocess.run([\"bash\",\"-c\",s]); sys.exit(r.returncode)'"
    with ThreadPoolExecutor(max_workers=len(NODES)) as ex:
        res = list(ex.map(lambda n: (n["name"], ssh_run_node(n, key_file, ssh_bin, cmd, 30)), NODES))
    out = []
    for name, (rc, stdout, _) in res:
        m = re.search(r"TRAIN_ALIVE=(\d+)", stdout)
        out.append({"name": name, "rc": rc, "alive": int(m.group(1)) if m else 0})
    return out


def analyze_trace_on_w0(key_file: Path, ssh_bin: str, trace_path: str) -> dict:
    py = f"""
import json, pathlib
p = pathlib.Path({trace_path!r})
if not p.is_file():
    print("__TRACE_ANALYSIS__" + json.dumps({{"exists": False, "path": str(p)}}))
else:
    data = json.loads(p.read_text(encoding="utf-8"))
    events = data.get("traceEvents", data if isinstance(data, list) else [])
    by_name = {{}}
    tx_db = []
    rx_plan = []
    rx_xready = []
    for ev in events:
        if ev.get("ph") not in ("X", "i", "I"):
            continue
        name = ev.get("name", "")
        ts = float(ev.get("ts", 0.0))
        dur = float(ev.get("dur", 0.0))
        tid = ev.get("tid", -1)
        st = by_name.setdefault(name, {{"cnt": 0, "min_ts": 1e18, "max_end": 0.0, "sum_dur": 0.0, "max_dur": 0.0}})
        st["cnt"] += 1
        if ts < st["min_ts"]: st["min_ts"] = ts
        if ts + dur > st["max_end"]: st["max_end"] = ts + dur
        st["sum_dur"] += dur
        if dur > st["max_dur"]: st["max_dur"] = dur
        if "Doorbell" in name:
            tx_db.append((ts, dur, tid, ev.get("args", {{}})))
        elif "PlanEmit" in name:
            rx_plan.append((ts, dur, tid))
        elif "XReady" in name:
            rx_xready.append((ts, tid))
    tx_db.sort()
    rx_plan.sort()
    rx_xready.sort()
    summary = {{}}
    for k, v in sorted(by_name.items()):
        summary[k] = {{
            "cnt": v["cnt"],
            "first_us": round(v["min_ts"], 2),
            "last_end_us": round(v["max_end"], 2),
            "mean_dur_us": round(v["sum_dur"] / max(1, v["cnt"]), 2),
            "max_dur_us": round(v["max_dur"], 2),
        }}
    out = {{
        "exists": True,
        "path": str(p),
        "bytes": p.stat().st_size,
        "total_events": len(events),
        "event_stats": summary,
        "first_8_doorbells": [
            {{"ts_us": round(t, 2), "dur_us": round(d, 2), "tid": tid, "args": a}}
            for t, d, tid, a in tx_db[:8]
        ],
        "last_4_doorbells": [
            {{"ts_us": round(t, 2), "dur_us": round(d, 2), "tid": tid, "args": a}}
            for t, d, tid, a in tx_db[-4:]
        ],
        "first_6_xready_us": [round(t, 2) for t, _ in rx_xready[:6]],
        "last_4_xready_us": [round(t, 2) for t, _ in rx_xready[-4:]],
    }}
    print("__TRACE_ANALYSIS__" + json.dumps(out, ensure_ascii=False))
"""
    rc, out, err = ssh_run_node(NODES[0], key_file, ssh_bin, b64_py(py), 30)
    idx = out.find("__TRACE_ANALYSIS__")
    if rc == 0 and idx >= 0:
        return json.loads(out[idx + 18:].splitlines()[0])
    return {"exists": False, "rc": rc, "err": err[-300:]}


def rebuild_host_binary(key_file: Path, ssh_bin: str) -> dict:
    sh = f"""set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
cd /mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-split32
python3 - <<'PY'
p = "tests/megamoe_pooled/dispatch_multirank_host.cpp"
s = open(p, "r", encoding="utf-8").read()
if "run.w4_l1 = 0x800ull;" not in s:
    s = s.replace("    run.wsf_l1 = 0x1000ull;", "    run.w4_l1 = 0x800ull;\\n    run.w4_l2 = 0x900ull;\\n    run.wsf_l1 = 0x1000ull;", 1)
    open(p, "w", encoding="utf-8").write(s)
PY
mkdir -p /tmp/tilexr/admin/build-split32
/usr/bin/g++ -O2 -std=c++20 -pthread \
  -Ideep_gemm/include -I"$ASCEND_HOME_PATH/include" \
  -L"$ASCEND_HOME_PATH/lib64" -Wl,-rpath,"$ASCEND_HOME_PATH/lib64" \
  -Wl,-rpath-link,"$ASCEND_HOME_PATH/lib64" -Wl,--allow-shlib-undefined \
  tests/megamoe_pooled/dispatch_multirank_host.cpp \
  -lascendcl -lhccl -lhcomm -lc_sec -ldl -o /tmp/tilexr/admin/build-split32/dispatch_multirank_host
cp /tmp/tilexr/admin/build-split32/dispatch_multirank_host "{BUILD_DIR}/dispatch_multirank_host.tmp.$$"
mv -f "{BUILD_DIR}/dispatch_multirank_host.tmp.$$" "{BUILD_DIR}/dispatch_multirank_host"
chmod +x "{BUILD_DIR}/dispatch_multirank_host"
echo REBUILD_HOST_OK
"""
    b = base64.b64encode(sh.encode("utf-8")).decode("ascii")
    cmd = f"python3 -c 'import base64,subprocess,sys; s=base64.b64decode(\"{b}\").decode(); r=subprocess.run([\"bash\",\"-c\",s]); sys.exit(r.returncode)'"
    rc, out, err = ssh_run_node(NODES[0], key_file, ssh_bin, cmd, 90)
    if rc == 0:
        with ThreadPoolExecutor(max_workers=len(NODES)) as ex:
            list(ex.map(lambda n: ssh_run_node(n, key_file, ssh_bin, f"ls -la {BUILD_DIR}/dispatch_multirank_host >/dev/null", 20), NODES))
    return {"ok": rc == 0, "rc": rc, "tail": (out + "\n" + err)[-400:]}


def main() -> int:
    ssh_bin = ma.find_openssh_tool("ssh") or "ssh"
    key_file = ma.find_private_key(KEY_PAIR, [Path.home() / ".ssh", Path.home(), Path.cwd()])
    if key_file is None:
        print(json.dumps({"error": "key not found"}))
        return 0

    rebuild_info = rebuild_host_binary(key_file, ssh_bin)
    if not rebuild_info["ok"]:
        print(clean_text(json.dumps({"status": "REBUILD_FAILED", "rebuild": rebuild_info}, ensure_ascii=False, indent=2)))
        return 0

    poll_info = poll_until_idle(key_file, ssh_bin, max_wait_s=600)
    if not poll_info.get("ready"):
        print(clean_text(json.dumps({"status": "POLL_TIMEOUT", "poll": poll_info}, ensure_ascii=False, indent=2)))
        return 0

    case_results = []
    best_case = None
    best_p50 = 1e18
    try:
        for case in CASES:
            t0 = time.monotonic()
            with ThreadPoolExecutor(max_workers=len(NODES)) as ex:
                res = list(ex.map(
                    lambda n: (n["name"], ssh_run_node(n, key_file, ssh_bin, make_node_launch_cmd(n, case), 180)),
                    NODES,
                ))
            all_ok = all(rc == 0 for _, (rc, _, _) in res)
            if not all_ok:
                cleanup_stragglers(key_file, ssh_bin)
            r0_out = ""
            errs = []
            for name, (rc, out, err) in res:
                if name == "worker-0":
                    r0_out = out
                if rc != 0:
                    errs.append({"node": name, "rc": rc, "tail": (out + "\n" + err)[-500:]})
            bench_line = ""
            verify_line = ""
            trace_lines = []
            for line in r0_out.splitlines():
                if "[MULTIRANK-VERIFY]" in line:
                    verify_line = line.strip()
                elif "[MULTIRANK-BENCH]" in line:
                    bench_line = line.strip()
                elif "[MULTIRANK-TRACE" in line or "[DISPATCH-TRACE]" in line or "TTFB(us):" in line or "FirstSendReadyIssue" in line or "FirstDoorbell" in line or "SendDoorbell" in line or "FusedRouteMetaCount" in line or "RecvPlanEmit" in line or "RecvPayloadCopy" in line or "PoolBarrierWait" in line or "DEndPublish" in line or "RouteReadyPublish" in line or "RecvExpertPlanPub" in line or "[TILEXR-PORTS]" in line or "[DIAG " in line:
                    trace_lines.append(line.strip())
            p50 = None
            m = re.search(r"p50=([0-9.]+)", bench_line)
            if m:
                p50 = float(m.group(1))
            if all_ok and p50 is not None and p50 < best_p50:
                best_p50 = p50
                best_case = case["name"]
            case_results.append({
                "name": case["name"],
                "ok": all_ok,
                "elapsed_s": round(time.monotonic() - t0, 1),
                "verify": verify_line,
                "bench": bench_line,
                "p50_us": p50,
                "trace_summary": trace_lines[:28],
                "errors": errs[:3],
            })
            if not all_ok:
                break

        best_trace = None
        if best_case:
            best_trace_path = f"{RUN_ROOT}/{best_case}/T1024_rank0000_trace.json"
            best_trace = analyze_trace_on_w0(key_file, ssh_bin, best_trace_path)
    finally:
        cleanup_stragglers(key_file, ssh_bin)
        keepalive = restart_train_keepalive(key_file, ssh_bin)

    out = {
        "status": "DONE",
        "poll": poll_info,
        "best_case": best_case,
        "best_p50_us": best_p50 if best_case else None,
        "cases": case_results,
        "best_trace": best_trace,
        "keepalive_train": keepalive,
    }
    print(clean_text(json.dumps(out, ensure_ascii=False, indent=2)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
