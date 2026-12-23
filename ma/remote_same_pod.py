#!/usr/bin/env python3
"""Executed on worker-0: incremental rebuild of urma_bench (90e7d173) and single-pod 64P (worker-0..7) BS=1024 test."""
import base64, concurrent.futures, datetime as dt, glob, json, os, re, shlex, statistics, subprocess, sys, time

USER = "d00943142"
JOB_NAME = "ma-job-4f641ec7-305a-4eee-9f78-2b663351d044"
OLD_REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-47073edb"
REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-90e7d173"
INSTALL_DIR = f"{OLD_REPO}/install"
BIN_DIR = f"{REPO}/bin"
TRAIN_PY = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py"
TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
TRAIN_BIN = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3"
EID_ROOTINFO = f"/tmp/tilexr/{USER}/{JOB_NAME}/hccl_rootinfo_eid.json"
WORKERS = json.loads("__WORKERS_JSON_B64__")
COMM_IP = WORKERS[0]["ip"]


def run_on_node(w, cmd, timeout=300):
    if w["name"] == "worker-0":
        p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    else:
        ssh_cmd = [
            "ssh", "-n", "-p", str(w["ssh_port"]),
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            f"root@{w['ssh_target']}", cmd,
        ]
        p = subprocess.run(ssh_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def run_all(cmd_fn, timeout=300):
    out = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(WORKERS)) as ex:
        futs = {ex.submit(run_on_node, w, cmd_fn(w), timeout): w["name"] for w in WORKERS}
        for fut, wname in futs.items():
            try:
                rc, so, se = fut.result()
                out[wname] = {"rc": rc, "stdout": so, "stderr": se}
            except Exception as exc:
                out[wname] = {"rc": -1, "stdout": "", "stderr": str(exc)}
    return out


def rebuild_bench():
    local_build = f"/tmp/tilexr/{USER}/{JOB_NAME}/build-90e7d173"
    sh = (
        "set -euo pipefail\n"
        "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
        "export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2\n"
        f'export TILEXR_INSTALL="{INSTALL_DIR}"\n'
        f'mkdir -p "{local_build}" "{BIN_DIR}.tmp"\n'
        f'cd "{REPO}"\n'
        f'cmake -S tools/urma_coalesce_bench -B "{local_build}" '
        '-DASCEND_HOME_PATH="$ASCEND_HOME_PATH" -DTILEXR_INSTALL="$TILEXR_INSTALL" '
        f'> "{local_build}/build.log" 2>&1\n'
        f'cmake --build "{local_build}" --target urma_bench -j16 >> "{local_build}/build.log" 2>&1\n'
        f'cp "{local_build}/urma_bench" "{BIN_DIR}.tmp/urma_bench"\n'
        f'cp "{local_build}/urma_coalesce_kernel.o" "{BIN_DIR}.tmp/urma_coalesce_kernel.o"\n'
        f'rm -rf "{BIN_DIR}" && mv "{BIN_DIR}.tmp" "{BIN_DIR}"\n'
        'echo "__REBUILD_OK__"\n'
    )
    b64 = base64.b64encode(sh.encode()).decode("ascii")
    rc, so, se = run_on_node(WORKERS[0], f"echo '{b64}' | base64 -d | bash", timeout=240)
    if rc != 0 or "__REBUILD_OK__" not in so:
        _, tail, _ = run_on_node(WORKERS[0], f"tail -n 30 '{local_build}/build.log' 2>/dev/null || true", timeout=20)
        raise RuntimeError(f"rebuild failed rc={rc}: {tail[-1200:]}")
    ref = run_all(lambda w: f"test -x '{BIN_DIR}/urma_bench' && test -f '{BIN_DIR}/urma_coalesce_kernel.o' && echo OK", timeout=30)
    if not all(r["rc"] == 0 for r in ref.values()):
        raise RuntimeError(f"NFS refresh failed: {ref}")


def prepare_eid_rootinfo():
    py = f"""
import json, os
dst = {EID_ROOTINFO!r}
os.makedirs(os.path.dirname(dst), exist_ok=True)
ri = json.load(open("/etc/hccl_rootinfo.json"))
for item in (ri.get("rank_list") or []):
    new_levels = []
    for lv in (item.get("level_list") or []):
        addrs = [a for a in (lv.get("rank_addr_list") or []) if a.get("addr_type") == "EID"]
        if addrs:
            lv2 = dict(lv)
            lv2["rank_addr_list"] = addrs
            new_levels.append(lv2)
    item["level_list"] = new_levels
tmp = dst + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(ri, f)
os.replace(tmp, dst)
print("__RI_OK__")
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_all(lambda w: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=30)
    if not all(r["rc"] == 0 and "__RI_OK__" in r["stdout"] for r in res.values()):
        raise RuntimeError(f"eid rootinfo failed: {res}")


def stop_train_only():
    py = f"""
import json, os, signal, subprocess, time
TRAIN_PY = {TRAIN_PY!r}
pids = []
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    pid = int(s)
    try:
        raw = open(f"/proc/{{pid}}/cmdline", "rb").read()
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]
        if any(TRAIN_PY in a for a in argv):
            pids.append(pid)
    except Exception:
        pass
p = subprocess.run("npu-smi info 2>/dev/null | awk '/Process id/{{f=1;next}} f && /^\\| [0-9]/{{print $4}}'", shell=True, capture_output=True, text=True)
npu_pids = [int(x) for x in p.stdout.split() if x.isdigit()]
foreign = [pid for pid in npu_pids if pid not in pids]
if foreign:
    print("__STOP__" + json.dumps({{"ok": False, "reason": "foreign_npu_procs", "foreign_pids": foreign}}))
    raise SystemExit(2)
for pid in pids:
    try: os.kill(pid, signal.SIGTERM)
    except ProcessLookupError: pass
deadline = time.monotonic() + 12.0
while time.monotonic() < deadline:
    if not [pid for pid in pids if os.path.exists(f"/proc/{{pid}}")]:
        break
    time.sleep(0.5)
for pid in [pid for pid in pids if os.path.exists(f"/proc/{{pid}}")]:
    try: os.kill(pid, signal.SIGKILL)
    except ProcessLookupError: pass
time.sleep(1.5)
p2 = subprocess.run("npu-smi info 2>/dev/null | awk '/Process id/{{f=1;next}} f && /^\\| [0-9]/{{print $4}}'", shell=True, capture_output=True, text=True)
rem = [int(x) for x in p2.stdout.split() if x.isdigit()]
print("__STOP__" + json.dumps({{"ok": len(rem) == 0, "stopped": len(pids), "remaining": rem}}))
if rem:
    raise SystemExit(1)
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_all(lambda w: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=60)
    ok = True
    detail = {}
    for w, r in res.items():
        info = None
        for ln in r["stdout"].splitlines():
            if "__STOP__" in ln:
                info = json.loads(ln.split("__STOP__", 1)[1])
        detail[w] = info or {"ok": False, "rc": r["rc"]}
        if not detail[w].get("ok"):
            ok = False
    return ok, detail


def restore_train():
    py = f"""
import json, os, signal, subprocess, time
TRAIN_PY = {TRAIN_PY!r}
TRAIN_DIR = {TRAIN_DIR!r}
TRAIN_BIN = {TRAIN_BIN!r}
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    pid = int(s)
    try:
        raw = open(f"/proc/{{pid}}/cmdline", "rb").read()
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]
        if argv and ("urma_bench" in argv[0] or "run_dispatch.py" in " ".join(argv)):
            os.kill(pid, signal.SIGKILL)
    except Exception:
        pass
time.sleep(1.0)
existing = set()
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    pid = int(s)
    try:
        raw = open(f"/proc/{{pid}}/cmdline", "rb").read()
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]
        if any(TRAIN_PY in a for a in argv) and len(argv) >= 3 and argv[2].isdigit():
            existing.add(int(argv[2]))
    except Exception:
        pass
for dev in range(8):
    if dev in existing: continue
    log_path = f"{{TRAIN_DIR}}/rank{{dev}}.log"
    with open(log_path, "ab") as lf, open(os.devnull, "rb") as dn:
        subprocess.Popen([TRAIN_BIN, TRAIN_PY, str(dev), "43200"], cwd="/root", stdin=dn, stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
time.sleep(4.0)
alive = sorted({{int(argv[2]) for s in os.listdir("/proc") if s.isdigit()
                 for raw in [open(f"/proc/{{s}}/cmdline", "rb").read()]
                 for argv in [[a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]]
                 if any(TRAIN_PY in a for a in argv) and len(argv) >= 3 and argv[2].isdigit()}})
print("__RESTORE__" + json.dumps({{"ok": len(alive) == 8, "alive": len(alive)}}))
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_all(lambda w: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=60)
    ok = True
    for w, r in res.items():
        info = None
        for ln in r["stdout"].splitlines():
            if "__RESTORE__" in ln:
                info = json.loads(ln.split("__RESTORE__", 1)[1])
        if not (info and info.get("ok")):
            ok = False
    return ok


def run_dispatch_phase(run_root, phase_name, port, bench_args, timeout=240):
    def make_cmd(w):
        wname = w["name"]
        node_idx = w["node_index"]
        out_dir = f"{run_root}/nodes/{wname}/results/{phase_name}"
        local_tmp = f"/tmp/tilexr/{USER}/{JOB_NAME}/{phase_name}"
        sh = (
            "set -euo pipefail\n"
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
            "export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2\n"
            f'export LD_LIBRARY_PATH="{INSTALL_DIR}/lib64:{INSTALL_DIR}/lib:${{LD_LIBRARY_PATH:-}}"\n'
            f'export TILEXR_UDMA_ROOTINFO_PATH="{EID_ROOTINFO}"\n'
            f'export PYTHONPYCACHEPREFIX="{local_tmp}/pycache"\n'
            f'export ASCEND_PROCESS_LOG_PATH="{local_tmp}/plog"\n'
            f'export ASCEND_CACHE_PATH="{local_tmp}/jit_cache"\n'
            f'mkdir -p "{out_dir}" "{local_tmp}/pycache" "{local_tmp}/plog" "{local_tmp}/jit_cache"\n'
            f'python3 "{REPO}/tools/urma_coalesce_bench/run_dispatch.py" '
            f'--build "{BIN_DIR}" --output "{out_dir}" '
            f'--nodes 8 --node-index {node_idx} --comm-ip {COMM_IP} --port {port} '
            + " ".join(bench_args)
            + f' > "{local_tmp}/runner.log" 2>&1\n'
            + 'echo "__DONE__"\n'
        )
        b64 = base64.b64encode(sh.encode()).decode("ascii")
        return f"echo '{b64}' | base64 -d | bash"
    return run_all(make_cmd, timeout=timeout)


def run_multijetty_phase(run_root, phase_name, port, six, two, fp8_scale, packs_csv, modes_csv, timeout=240):
    def make_cmd(w):
        wname = w["name"]
        node_idx = w["node_index"]
        out_dir = f"{run_root}/nodes/{wname}/results/{phase_name}"
        local_tmp = f"/tmp/tilexr/{USER}/{JOB_NAME}/{phase_name}"
        sh = (
            "set -euo pipefail\n"
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
            "export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2\n"
            f'export LD_LIBRARY_PATH="{INSTALL_DIR}/lib64:{INSTALL_DIR}/lib:${{LD_LIBRARY_PATH:-}}"\n'
            f'export TILEXR_UDMA_ROOTINFO_PATH="{EID_ROOTINFO}"\n'
            f'export TILEXR_COMM_ID="{COMM_IP}:{port}"\n'
            'export TILEXR_ENABLE_UDMA=1\n'
            'export TILEXR_UDMA_USE_PEER_MEM=0\n'
            f'export TILEXR_UDMA_SHARED_QP_COUNT={six + two}\n'
            f'export TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT={six}\n'
            f'export TILEXR_WRITE_FP8_SCALE={"1" if fp8_scale else "0"}\n'
            f'export ASCEND_PROCESS_LOG_PATH="{local_tmp}/plog"\n'
            f'export ASCEND_CACHE_PATH="{local_tmp}/jit_cache"\n'
            f'mkdir -p "{out_dir}" "{local_tmp}/plog" "{local_tmp}/jit_cache"\n'
            'pids=()\n'
            'for dev in 0 1 2 3 4 5 6 7; do\n'
            f'  rank=$(( {node_idx} * 8 + dev ))\n'
            f'  "{BIN_DIR}/urma_bench" $rank 64 $dev 1024 1 16 write single clos_fullmesh expert_peer direct '
            f'{six} {two} 0 "{BIN_DIR}/urma_coalesce_kernel.o" --batch-matrix 5120 {packs_csv} 1024 {modes_csv} '
            f'> "{out_dir}/rank${{rank}}.log" 2>&1 &\n'
            '  pids+=($!)\n'
            'done\n'
            'fail=0\n'
            'for p in "${pids[@]}"; do wait "$p" || fail=1; done\n'
            'test "$fail" -eq 0\n'
            'echo "__DONE__"\n'
        )
        b64 = base64.b64encode(sh.encode()).decode("ascii")
        return f"echo '{b64}' | base64 -d | bash"
    return run_all(make_cmd, timeout=timeout)


def collect_dispatch(run_root, phase_name):
    root = f"{run_root}/nodes/worker-0/results/{phase_name}"
    rows = []
    for p in sorted(glob.glob(root + "/*/result.json")):
        d = json.load(open(p))
        c = d["case"]
        bw = d["bandwidth_gb_s_per_rank"]
        us = d["slowest_rank_us"]
        rows.append(
            f"{phase_name},{c['group_mode']},{c['bs']},{c['row_bytes']},{c['pack']},{c['batch']},{c['six']}:{c['two']},"
            f"{us['p50']:.2f},{bw['total']['p50']:.3f},{bw.get('clos',{}).get('p50',0.0):.3f},{bw.get('fullmesh',{}).get('p50',0.0):.3f}"
        )
    return rows


def collect_multijetty(run_root, phase_name, qps_label, rb):
    log_path = f"{run_root}/nodes/worker-0/results/{phase_name}/rank0.log"
    if not os.path.isfile(log_path):
        return []
    lines = open(log_path, encoding="utf-8", errors="replace").read().splitlines()
    blocks = {}
    cur = None
    for ln in lines:
        if ln.startswith("URMA_CASE_BEGIN "):
            cur = ln.removeprefix("URMA_CASE_BEGIN ")
            blocks[cur] = []
        elif cur is not None:
            blocks[cur].append(ln)
    rows = []
    for key, blines in blocks.items():
        # key format: h5120-1024-write-1-group32p_interleaved
        parts = key.split("-")
        pack = parts[3] if len(parts) > 3 else "?"
        mode = parts[4] if len(parts) > 4 else key
        ledger = None
        samples = []
        for ln in blines:
            if ln.startswith("URMA_LEDGER "):
                ledger = json.loads(ln.removeprefix("URMA_LEDGER "))
            elif ln.startswith("URMA_SAMPLE "):
                samples.append(json.loads(ln.removeprefix("URMA_SAMPLE ")))
        if not ledger or not samples:
            continue
        six_b = sum(r[0] for r in ledger)
        two_b = sum(r[1] for r in ledger)
        mesh_b = sum(r[2] for r in ledger)
        clos_b = six_b + two_b
        tot_b = clos_b + mesh_b
        slow = [max(s) for s in samples]
        p50_us = statistics.median(slow)
        tot_bw = statistics.median([tot_b / (1000.0 * u * 64) for u in slow])
        clos_bw = statistics.median([clos_b / (1000.0 * u * 64) for u in slow])
        mesh_bw = statistics.median([mesh_b / (1000.0 * u * 64) for u in slow])
        rows.append(f"{phase_name},{mode},1024,{rb},{pack},16,{qps_label},{p50_us:.2f},{tot_bw:.3f},{clos_bw:.3f},{mesh_bw:.3f}")
    return rows


t0 = time.monotonic()
ts = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y%m%d_%H%M%S")
run_root = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/{ts}_same_pod_bs1024"
out = {"ok": False, "run_root": run_root, "hosts": [w["host"] for w in WORKERS], "csv": []}
stopped = False
try:
    rebuild_bench()
    prepare_eid_rootinfo()
    stop_ok, stop_detail = stop_train_only()
    out["stop_ok"] = stop_ok
    if not stop_ok:
        out["stop_detail"] = stop_detail
        raise RuntimeError("stop_train_only failed")
    stopped = True

    # Phase 1: Dispatch 16:8 db=8 BS=1024 FP8(5120) & BF16(10240)
    r1 = run_dispatch_phase(run_root, "disp_16_8_db8", 28810, [
        "--timeout", "90", "--bs", "1024", "--row-bytes", "5120", "10240",
        "--qps", "16:8", "--batches", "8", "--mesh-transports", "urma",
        "--group-modes", "group32_interleaved", "group32_interleaved_nodrain", "group32", "flat64",
    ])
    out["r1_ok"] = all(r["rc"] == 0 and "__DONE__" in r["stdout"] for r in r1.values())
    out["csv"].extend(collect_dispatch(run_root, "disp_16_8_db8"))

    # Phase 2: Dispatch 16:8 db=16 BS=1024 FP8(5120) & BF16(10240)
    r2 = run_dispatch_phase(run_root, "disp_16_8_db16", 28820, [
        "--timeout", "90", "--bs", "1024", "--row-bytes", "5120", "10240",
        "--qps", "16:8", "--batches", "16", "--mesh-transports", "urma",
        "--group-modes", "group32_interleaved", "group32_interleaved_nodrain", "flat64",
    ])
    out["r2_ok"] = all(r["rc"] == 0 and "__DONE__" in r["stdout"] for r in r2.values())
    out["csv"].extend(collect_dispatch(run_root, "disp_16_8_db16"))

    # Phase 3: multiJetty 48:16 batch_tail_fenced BF16(10240) & FP8+scale(5280)
    r3 = run_multijetty_phase(run_root, "mj_48_16_bf16", 28840, 48, 16, False, "1,4", "group32p_interleaved,group32p,flat64p")
    out["r3_ok"] = all(r["rc"] == 0 and "__DONE__" in r["stdout"] for r in r3.values())
    if out["r3_ok"]:
        out["csv"].extend(collect_multijetty(run_root, "mj_48_16_bf16", "48:16", 10240))
    else:
        _, t3, _ = run_on_node(WORKERS[0], f"tail -n 20 {run_root}/nodes/worker-0/results/mj_48_16_bf16/rank0.log 2>/dev/null || true", 20)
        out["r3_err"] = t3[-500:]

    r4 = run_multijetty_phase(run_root, "mj_48_16_fp8s", 28860, 48, 16, True, "1,4", "group32p_interleaved,flat64p")
    out["r4_ok"] = all(r["rc"] == 0 and "__DONE__" in r["stdout"] for r in r4.values())
    if out["r4_ok"]:
        out["csv"].extend(collect_multijetty(run_root, "mj_48_16_fp8s", "48:16", 5280))

    out["ok"] = bool(out["r1_ok"] and out["r2_ok"])
except Exception as exc:
    out["error"] = str(exc)
finally:
    if stopped:
        out["restore_ok"] = restore_train()
    out["elapsed_s"] = round(time.monotonic() - t0, 2)

print("__MA_JSON__" + json.dumps(out, ensure_ascii=False))
