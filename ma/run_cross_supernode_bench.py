#!/usr/bin/env python3
"""Orchestrate cross-supernode (32P + 32P) Dispatch bandwidth benchmark safely with train.py stop & guaranteed restore."""
import base64, concurrent.futures, datetime as dt, json, shlex, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

USER = "d00943142"
JOB_NAME = "ma-job-4f641ec7-305a-4eee-9f78-2b663351d044"
REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-47073edb"
BIN_DIR = f"{REPO}/bin"
INSTALL_DIR = f"{REPO}/install"
TRAIN_PY = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py"
TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
TRAIN_BIN = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3"

# 4 nodes from Supernode A (q5fbm, ranks 0..31) + 4 nodes from Supernode B (cc2cn, ranks 32..63)
SELECTED = [
    ("worker-0", 0),
    ("worker-1", 1),
    ("worker-2", 2),
    ("worker-3", 3),
    ("worker-8", 4),
    ("worker-9", 5),
    ("worker-10", 6),
    ("worker-11", 7),
]
SELECTED_NAMES = [w for w, _ in SELECTED]
COMM_IP = "10.129.108.50"  # worker-0


def ssh_worker(ssh_bin, entry, key_file, w_info, cmd, timeout=300):
    target = w_info.get("ssh_target") or w_info["ip"]
    port = w_info.get("ssh_port")
    if w_info["name"] == "worker-0":
        ssh_cmd = [ssh_bin, *mw.entry_ssh_base_opts(key_file, entry["port"]),
                   f"{entry['user']}@{entry['host']}", cmd]
    else:
        proxy = mw.build_proxy_command(ssh_bin, entry, key_file)
        ssh_cmd = [
            ssh_bin, "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=5",
            "-i", str(key_file), "-o", f"ProxyCommand={proxy}",
            "-p", str(port), f"root@{target}", cmd,
        ]
    p = subprocess.run(ssh_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def run_parallel(ssh_bin, entry, key_file, w_map, cmd_fn, timeout=300):
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(SELECTED)) as ex:
        futs = {
            ex.submit(ssh_worker, ssh_bin, entry, key_file, w_map[wname], cmd_fn(wname, idx), timeout): wname
            for wname, idx in SELECTED
        }
        for fut, wname in futs.items():
            try:
                rc, so, se = fut.result()
                results[wname] = {"rc": rc, "stdout": so, "stderr": se}
            except Exception as exc:
                results[wname] = {"rc": -1, "stdout": "", "stderr": str(exc)}
    return results


def stop_train_only(ssh_bin, entry, key_file, w_map):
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

# Check if any non-train.py process is on NPU first
p = subprocess.run("npu-smi info 2>/dev/null | awk '/Process id/{{f=1;next}} f && /^\\| [0-9]/{{print $4}}'", shell=True, capture_output=True, text=True)
npu_pids = [int(x) for x in p.stdout.split() if x.isdigit()]
foreign = [pid for pid in npu_pids if pid not in pids]
if foreign:
    print("__STOP__" + json.dumps({{"ok": False, "reason": "foreign_npu_procs", "foreign_pids": foreign, "train_pids": pids}}))
    raise SystemExit(2)

for pid in pids:
    try: os.kill(pid, signal.SIGTERM)
    except ProcessLookupError: pass

deadline = time.monotonic() + 12.0
while time.monotonic() < deadline:
    alive = [pid for pid in pids if os.path.exists(f"/proc/{{pid}}")]
    if not alive: break
    time.sleep(0.5)

alive = [pid for pid in pids if os.path.exists(f"/proc/{{pid}}")]
for pid in alive:
    try: os.kill(pid, signal.SIGKILL)
    except ProcessLookupError: pass
if alive:
    time.sleep(1.5)

p2 = subprocess.run("npu-smi info 2>/dev/null | awk '/Process id/{{f=1;next}} f && /^\\| [0-9]/{{print $4}}'", shell=True, capture_output=True, text=True)
rem = [int(x) for x in p2.stdout.split() if x.isdigit()]
print("__STOP__" + json.dumps({{"ok": len(rem) == 0, "stopped": len(pids), "remaining_npu_pids": rem}}))
if rem:
    raise SystemExit(1)
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_parallel(ssh_bin, entry, key_file, w_map,
                       lambda w, i: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=60)
    out = {}
    all_ok = True
    for w, r in res.items():
        info = None
        for ln in r["stdout"].splitlines():
            if "__STOP__" in ln:
                info = json.loads(ln.split("__STOP__", 1)[1])
        out[w] = info or {"ok": False, "rc": r["rc"], "err": r["stderr"][-200:]}
        if not out[w].get("ok"):
            all_ok = False
    return all_ok, out


def restore_train(ssh_bin, entry, key_file, w_map):
    py = f"""
import json, os, signal, subprocess, time

TRAIN_PY = {TRAIN_PY!r}
TRAIN_DIR = {TRAIN_DIR!r}
TRAIN_BIN = {TRAIN_BIN!r}

# First clean up any leftover urma_bench only (never other user processes)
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

# Check existing train.py per device
existing_devs = set()
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    pid = int(s)
    try:
        raw = open(f"/proc/{{pid}}/cmdline", "rb").read()
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]
        if any(TRAIN_PY in a for a in argv) and len(argv) >= 3 and argv[2].isdigit():
            existing_devs.add(int(argv[2]))
    except Exception:
        pass

started = []
for dev in range(8):
    if dev in existing_devs:
        continue
    log_path = f"{{TRAIN_DIR}}/rank{{dev}}.log"
    with open(log_path, "ab") as lf, open(os.devnull, "rb") as dn:
        subprocess.Popen(
            [TRAIN_BIN, TRAIN_PY, str(dev), "43200"],
            cwd="/root", stdin=dn, stdout=lf, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    started.append(dev)

time.sleep(4.0)
alive_devs = []
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    pid = int(s)
    try:
        raw = open(f"/proc/{{pid}}/cmdline", "rb").read()
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]
        if any(TRAIN_PY in a for a in argv) and len(argv) >= 3 and argv[2].isdigit():
            alive_devs.append(int(argv[2]))
    except Exception:
        pass
alive_devs = sorted(set(alive_devs))
print("__RESTORE__" + json.dumps({{"ok": len(alive_devs) == 8, "started": started, "alive_devs": alive_devs}}))
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_parallel(ssh_bin, entry, key_file, w_map,
                       lambda w, i: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=60)
    out = {}
    all_ok = True
    for w, r in res.items():
        info = None
        for ln in r["stdout"].splitlines():
            if "__RESTORE__" in ln:
                info = json.loads(ln.split("__RESTORE__", 1)[1])
        out[w] = info or {"ok": False, "rc": r["rc"], "err": r["stderr"][-200:]}
        if not out[w].get("ok"):
            all_ok = False
    return all_ok, out


def run_bench_phase(ssh_bin, entry, key_file, w_map, run_root, phase_name, port, env_extra, bench_args, timeout):
    def make_cmd(wname, node_idx):
        out_dir = f"{run_root}/nodes/{wname}/results/{phase_name}"
        local_tmp = f"/tmp/tilexr/{USER}/{JOB_NAME}/{phase_name}"
        env_lines = "\n".join(f"export {k}={shlex.quote(str(v))}" for k, v in env_extra.items())
        sh = (
            "set -euo pipefail\n"
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
            "export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2\n"
            f'export LD_LIBRARY_PATH="{INSTALL_DIR}/lib64:{INSTALL_DIR}/lib:${{LD_LIBRARY_PATH:-}}"\n'
            f'export PYTHONPYCACHEPREFIX="{local_tmp}/pycache"\n'
            f'export ASCEND_PROCESS_LOG_PATH="{local_tmp}/plog"\n'
            f'export ASCEND_CACHE_PATH="{local_tmp}/jit_cache"\n'
            f'mkdir -p "{out_dir}" "{local_tmp}/pycache" "{local_tmp}/plog" "{local_tmp}/jit_cache"\n'
            + env_lines + "\n"
            f'python3 "{REPO}/tools/urma_coalesce_bench/run_dispatch.py" '
            f'--build "{BIN_DIR}" --output "{out_dir}" '
            f'--nodes 8 --node-index {node_idx} --comm-ip {COMM_IP} --port {port} '
            + " ".join(bench_args)
            + f' > "{local_tmp}/runner.log" 2>&1\n'
            + 'echo "__BENCH_DONE__"\n'
        )
        b64 = base64.b64encode(sh.encode()).decode("ascii")
        return f"echo '{b64}' | base64 -d | bash"
    return run_parallel(ssh_bin, entry, key_file, w_map, make_cmd, timeout=timeout)


def fetch_diag(ssh_bin, entry, key_file, w_map, run_root, phase_name):
    cmd = (
        f"tail -n 30 /tmp/tilexr/{USER}/{JOB_NAME}/{phase_name}/runner.log "
        f"{run_root}/nodes/worker-0/results/{phase_name}/batches/qp*/rank0.log 2>/dev/null | tail -c 1800"
    )
    _, so0, _ = ssh_worker(ssh_bin, entry, key_file, w_map["worker-0"], cmd, timeout=30)
    cmd8 = (
        f"tail -n 30 /tmp/tilexr/{USER}/{JOB_NAME}/{phase_name}/runner.log "
        f"{run_root}/nodes/worker-8/results/{phase_name}/batches/qp*/rank32.log 2>/dev/null | tail -c 1200"
    )
    _, so8, _ = ssh_worker(ssh_bin, entry, key_file, w_map["worker-8"], cmd8, timeout=30)
    return {"worker0_tail": so0.strip()[-1500:], "worker8_tail": so8.strip()[-1000:]}


def main():
    t0 = time.monotonic()
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    ssh_bin = mw.resolve_ssh_bin()
    entry = parsed["entry"]

    # Discover all worker endpoints
    conn = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd="hostname", selected_workers=SELECTED_NAMES, timeout=60,
    )
    if not conn.get("all_ok"):
        raise RuntimeError(f"Worker connect failed: {conn}")
    w_map = {w["name"]: w for w in conn["workers"]}

    # Inspect net_layer=1 superpod IDs across all 16 servers from jobstart_hccl.json
    hccl_py = """
import json
rt = json.load(open("/user/config/jobstart_hccl.json"))
rl = rt.get("rank_list") or []
srvs = []
for i in range(0, len(rl), 8):
    item = rl[i]
    lmap = {lv.get("net_layer"): lv.get("net_instance_id") for lv in (item.get("level_list") or [])}
    srvs.append({"rank0": item.get("rank_id"), "local_id": item.get("local_id"), "layer1": lmap.get(1), "layer0": lmap.get(0)})
print("__SP__" + json.dumps(srvs))
"""
    b64 = base64.b64encode(hccl_py.encode()).decode("ascii")
    _, sp_so, _ = ssh_worker(ssh_bin, entry, key_file, w_map["worker-0"],
                             f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=30)
    sp_info = None
    for ln in sp_so.splitlines():
        if "__SP__" in ln:
            sp_info = json.loads(ln.split("__SP__", 1)[1])

    ts = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y%m%d_%H%M%S")
    run_root = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/{ts}_cross_supernode_bw"

    report = {
        "ok": False,
        "run_root": run_root,
        "selected_workers": [
            {"node_index": idx, "worker": w, "host": (w_map[w].get("stdout") or "").strip(), "ip": w_map[w]["ip"]}
            for w, idx in SELECTED
        ],
        "superpod_layer1_unique": sorted({s["layer1"] for s in (sp_info or []) if s.get("layer1")}),
        "superpod_map": sp_info,
        "smoke_attempts": [],
        "results": [],
    }

    stopped = False
    try:
        stop_ok, stop_detail = stop_train_only(ssh_bin, entry, key_file, w_map)
        report["stop_train"] = {"ok": stop_ok, "detail": stop_detail}
        if not stop_ok:
            raise RuntimeError("Failed to stop train.py cleanly (or foreign NPU process present)")
        stopped = True

        # Smoke test: 1 case (bs=512, row_bytes=5120, group32_interleaved, 16:8, urma)
        smoke_args = [
            "--timeout", "90", "--bs", "512", "--row-bytes", "5120",
            "--qps", "16:8", "--mesh-transports", "urma", "--group-modes", "group32_interleaved",
        ]
        working_env = None
        candidates = [
            ("ipc1_memclock", {}, 28710),
            ("ipc0_rdmaclock", {"TILEXR_ENABLE_IPC": "0", "TILEXR_CLOCK_TRANSPORT": "rdma"}, 28720),
        ]
        for mode_name, env_extra, port in candidates:
            sres = run_bench_phase(ssh_bin, entry, key_file, w_map, run_root, f"smoke_{mode_name}",
                                   port, env_extra, smoke_args, timeout=150)
            all_zero = all(r["rc"] == 0 and "__BENCH_DONE__" in r["stdout"] for r in sres.values())
            attempt = {
                "mode": mode_name, "env": env_extra, "ok": all_zero,
                "rcs": {w: r["rc"] for w, r in sres.items()},
            }
            if not all_zero:
                attempt["diag"] = fetch_diag(ssh_bin, entry, key_file, w_map, run_root, f"smoke_{mode_name}")
            report["smoke_attempts"].append(attempt)
            if all_zero:
                working_env = (mode_name, env_extra)
                break

        if not working_env:
            raise RuntimeError("All smoke modes failed; see smoke_attempts")

        mode_name, env_extra = working_env
        report["working_mode"] = mode_name

        # Full matrix: BS 512..4096 step 512 x row_bytes (5120, 5280, 10240) x (group32_interleaved, group32, flat64)
        full_args = [
            "--timeout", "120",
            "--bs", "512", "1024", "1536", "2048", "2560", "3072", "3584", "4096",
            "--row-bytes", "5120", "5280", "10240",
            "--qps", "16:8",
            "--mesh-transports", "urma",
            "--group-modes", "group32_interleaved", "group32", "flat64",
        ]
        fres = run_bench_phase(ssh_bin, entry, key_file, w_map, run_root, "full_urma",
                               28740, env_extra, full_args, timeout=600)
        full_ok = all(r["rc"] == 0 and "__BENCH_DONE__" in r["stdout"] for r in fres.values())
        report["full_urma_rcs"] = {w: r["rc"] for w, r in fres.items()}
        if not full_ok:
            report["full_urma_diag"] = fetch_diag(ssh_bin, entry, key_file, w_map, run_root, "full_urma")

        # Collect compact results from worker-0
        collect_py = f"""
import glob, json, os
root = "{run_root}/nodes/worker-0/results/full_urma"
rows = []
for p in sorted(glob.glob(root + "/*/result.json")):
    d = json.load(open(p))
    c = d["case"]
    bw = d["bandwidth_gb_s_per_rank"]
    us = d["slowest_rank_us"]
    rows.append({{
        "gm": c["group_mode"],
        "bs": c["bs"],
        "rb": c["row_bytes"],
        "mt": c["mesh_transport"],
        "p50_us": round(us["p50"], 2),
        "min_us": round(us["min"], 2),
        "max_us": round(us["max"], 2),
        "tot_p50": round(bw["total"]["p50"], 3),
        "tot_mean": round(bw["total"]["mean"], 3),
        "clos_p50": round(bw.get("clos", {{}}).get("p50", 0.0), 3),
        "mesh_p50": round(bw.get("fullmesh", {{}}).get("p50", 0.0), 3),
        "sq_bb": d["max_sq_bb_per_qp"],
        "cqes": d["max_cqes_per_qp"],
        "slots": d["source_slots_min_rank"],
    }})
print("__RES__" + json.dumps(rows, ensure_ascii=False))
"""
        b64c = base64.b64encode(collect_py.encode()).decode("ascii")
        _, r_so, _ = ssh_worker(ssh_bin, entry, key_file, w_map["worker-0"],
                                f"python3 -c 'import base64; exec(base64.b64decode(\"{b64c}\").decode())'", timeout=60)
        for ln in r_so.splitlines():
            if "__RES__" in ln:
                report["results"] = json.loads(ln.split("__RES__", 1)[1])

        report["ok"] = bool(full_ok and len(report["results"]) == 72)
    except Exception as exc:
        report["error"] = str(exc)
    finally:
        if stopped:
            rest_ok, rest_detail = restore_train(ssh_bin, entry, key_file, w_map)
            report["restore_train"] = {"ok": rest_ok, "detail": rest_detail}
        report["elapsed_s"] = round(time.monotonic() - t0, 2)

    print(json.dumps(report, ensure_ascii=False))
    if not report.get("ok"):
        sys.exit(1)


if __name__ == "__main__":
    main()
