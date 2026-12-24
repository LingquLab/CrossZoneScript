#!/usr/bin/env python3
"""Executed on worker-0 (job 08e534e0 / a5-1): check superpod map, 2-node 1/4/8-card L1 check, and 64P stagger4_drain clos_fullmesh."""
import base64, concurrent.futures, datetime as dt, glob, json, os, socket, subprocess, sys, time

USER = "d00943142"
LOCAL_HOST = socket.gethostname()
JOB_NAME = "ma-job-08e534e0-0b5b-4112-a70a-ceed43014e2c"
REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-e3629554"
INSTALL_DIR = f"{REPO}/install"
BIN_DIR = f"{REPO}/bin"
TRAIN_PY = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py"
TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
TRAIN_BIN = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3"
EID_ROOTINFO = f"/tmp/tilexr/{USER}/{JOB_NAME}/hccl_rootinfo_eid.json"
ALL_WORKERS = json.loads("__WORKERS_JSON_B64__")
W_BY_NAME = {w["name"]: w for w in ALL_WORKERS}


def run_on_node(w, cmd, timeout=420):
    if w.get("host") and w["host"] == LOCAL_HOST:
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


def run_group(wnames, cmd_fn, timeout=420):
    out = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(wnames))) as ex:
        futs = {ex.submit(run_on_node, W_BY_NAME[wn], cmd_fn(wn, idx), timeout): wn for idx, wn in enumerate(wnames)}
        for fut, wn in futs.items():
            try:
                rc, so, se = fut.result()
                out[wn] = {"rc": rc, "stdout": so, "stderr": se}
            except Exception as exc:
                out[wn] = {"rc": -1, "stdout": "", "stderr": str(exc)}
    return out


def inspect_superpods():
    sp_map = {}
    ip_to_w = {w["ip"]: w["name"] for w in ALL_WORKERS}
    for path in ("/user/config/jobstart_hccl.json", "/etc/hccl_rootinfo.json"):
        if not os.path.isfile(path):
            continue
        try:
            d = json.load(open(path))
            for item in (d.get("rank_list") or []):
                sp = item.get("super_pod_id")
                if sp is None:
                    continue
                for k in ("container_ip", "server_id", "host_ip", "server_ip"):
                    val = str(item.get(k) or "")
                    if val in ip_to_w:
                        sp_map[ip_to_w[val]] = str(sp)
            for sp in (d.get("super_pod_list") or []):
                sp_id = str(sp.get("super_pod_id"))
                for s in (sp.get("server_list") or []):
                    sid = str(s.get("server_id") or "")
                    if sid in ip_to_w:
                        sp_map[ip_to_w[sid]] = sp_id
        except Exception:
            pass
    return sp_map


def resolve_comm_ip(wname):
    w = W_BY_NAME[wname]
    rc, so, _ = run_on_node(
        w,
        "python3 -c \"import subprocess; out=subprocess.check_output(['ip','-4','-o','addr','show','dev','eth0'],text=True); print('__IP__' + out.split()[3].split('/')[0])\"",
        timeout=15,
    )
    for ln in (so or "").splitlines():
        if "__IP__" in ln:
            return ln.split("__IP__", 1)[1].strip()
    return w["ip"]


def prepare_nodes(wnames):
    py = f"""
import json, os
assert os.access({BIN_DIR + '/urma_bench'!r}, os.X_OK)
assert os.path.isfile({BIN_DIR + '/urma_coalesce_kernel.o'!r})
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
print("__PREP_OK__")
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_group(wnames, lambda w, i: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=45)
    if not all(r["rc"] == 0 and "__PREP_OK__" in r["stdout"] for r in res.values()):
        raise RuntimeError(f"prepare_nodes failed: {res}")


def stop_train_if_running(wnames):
    py = """
import json, os, signal, subprocess, time
pids = []
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    pid = int(s)
    try:
        raw = open(f"/proc/{pid}/cmdline", "rb").read()
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]
        if any(os.path.basename(a) == "train.py" for a in argv):
            pids.append(pid)
    except Exception:
        pass
p = subprocess.run("npu-smi info 2>/dev/null | awk '/Process id/{f=1;next} f && /^\\| [0-9]/{print $4}'", shell=True, capture_output=True, text=True)
npu_pids = sorted(set(int(x) for x in p.stdout.split() if x.isdigit()))
foreign = [pid for pid in npu_pids if pid not in pids]
if foreign:
    print("__STOP__" + json.dumps({"ok": False, "reason": "foreign_npu_procs", "foreign_pids": foreign}))
    raise SystemExit(2)
for pid in pids:
    try: os.kill(pid, signal.SIGTERM)
    except ProcessLookupError: pass
if pids:
    deadline = time.monotonic() + 12.0
    while time.monotonic() < deadline:
        if not [pid for pid in pids if os.path.exists(f"/proc/{pid}")]:
            break
        time.sleep(0.5)
    for pid in [pid for pid in pids if os.path.exists(f"/proc/{pid}")]:
        try: os.kill(pid, signal.SIGKILL)
        except ProcessLookupError: pass
rem = []
for _ in range(12):
    p2 = subprocess.run("npu-smi info 2>/dev/null | awk '/Process id/{f=1;next} f && /^\\| [0-9]/{print $4}'", shell=True, capture_output=True, text=True)
    rem = [int(x) for x in p2.stdout.split() if x.isdigit()]
    if not rem:
        break
    time.sleep(1.0)
print("__STOP__" + json.dumps({"ok": len(rem) == 0, "stopped": len(pids), "remaining": rem}))
if rem:
    raise SystemExit(1)
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_group(wnames, lambda w, i: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=60)
    ok = True
    stopped_nodes = []
    details = {}
    for w, r in res.items():
        info = None
        for ln in r["stdout"].splitlines():
            if "__STOP__" in ln:
                info = json.loads(ln.split("__STOP__", 1)[1])
        if not (info and info.get("ok")):
            ok = False
            details[w] = {"rc": r["rc"], "info": info}
        elif info.get("stopped", 0) > 0:
            stopped_nodes.append(w)
    return ok, stopped_nodes, details


def restore_train(wnames):
    if not wnames:
        return True
    py = f"""
import os, signal, subprocess, time
TRAIN_PY = {TRAIN_PY!r}
TRAIN_DIR = {TRAIN_DIR!r}
TRAIN_BIN = {TRAIN_BIN!r}
if os.path.isfile(TRAIN_PY):
    for dev in range(8):
        log_path = f"{{TRAIN_DIR}}/rank{{dev}}.log"
        with open(log_path, "ab") as lf, open(os.devnull, "rb") as dn:
            subprocess.Popen([TRAIN_BIN, TRAIN_PY, str(dev), "43200"], cwd="/root", stdin=dn, stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
    time.sleep(3.5)
print("__RESTORE_OK__")
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    run_group(wnames, lambda w, i: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=60)
    return True


def run_batch(wnames, run_root, tag, port, scenario, modes, rbs):
    comm_ip = resolve_comm_ip(wnames[0])
    bench_args = [
        "--timeout", "240",
        "--scenarios", scenario,
        "--bs", "1024",
        "--row-bytes", *[str(x) for x in rbs],
        "--qps", "16:8",
        "--packs", "1", "--batches", "8",
        "--mesh-transports", "urma",
        "--group-modes", *modes,
    ]
    def make_cmd(wname, node_idx):
        out_dir = f"{run_root}/nodes/{wname}/results/{tag}"
        local_tmp = f"/tmp/tilexr/{USER}/{JOB_NAME}/{tag}"
        sh = (
            "set -euo pipefail\n"
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
            "export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2\n"
            f'export LD_LIBRARY_PATH="{INSTALL_DIR}/lib64:{INSTALL_DIR}/lib:${{LD_LIBRARY_PATH:-}}"\n'
            f'export TILEXR_UDMA_ROOTINFO_PATH="{EID_ROOTINFO}"\n'
            'export TILEXR_UDMA_JFS_FLAG="2"\n'
            'export TILEXR_UDMA_TP_TYPE="1"\n'
            'export TILEXR_UDMA_SHARE_TP="1"\n'
            'export TILEXR_ENABLE_IPC="0"\n'
            f'export PYTHONPYCACHEPREFIX="{local_tmp}/pycache"\n'
            f'export ASCEND_PROCESS_LOG_PATH="{local_tmp}/plog"\n'
            f'export ASCEND_CACHE_PATH="{local_tmp}/jit_cache"\n'
            f'rm -rf "{local_tmp}" && mkdir -p "{out_dir}" "{local_tmp}/pycache" "{local_tmp}/plog" "{local_tmp}/jit_cache"\n'
            f'python3 "{REPO}/tools/urma_coalesce_bench/run_dispatch.py" '
            f'--build "{BIN_DIR}" --output "{out_dir}" '
            f'--nodes {len(wnames)} --node-index {node_idx} --comm-ip {comm_ip} --port {port} '
            + " ".join(bench_args)
            + f' > "{local_tmp}/runner.log" 2>&1\n'
            + 'echo "__DONE__"\n'
        )
        b64 = base64.b64encode(sh.encode()).decode("ascii")
        return f"echo '{b64}' | base64 -d | bash"
    res = run_group(wnames, make_cmd, timeout=420)
    ok = all(r["rc"] == 0 and "__DONE__" in r["stdout"] for r in res.values())
    diag = None
    if not ok:
        lead = W_BY_NAME[wnames[0]]
        _, log_tail, _ = run_on_node(lead, f"tail -n 20 '/tmp/tilexr/{USER}/{JOB_NAME}/{tag}/runner.log' 2>/dev/null || true", timeout=20)
        _, r0_tail, _ = run_on_node(lead, f"tail -n 15 '{run_root}/nodes/{wnames[0]}/results/{tag}/batches/qp16_8/rank0.log' 2>/dev/null || true", timeout=20)
        diag = (log_tail[-300:] + " || R0: " + r0_tail[-300:])
    return ok, diag


def collect_csv(run_root, lead_worker, tag):
    out_dir = f"{run_root}/nodes/{lead_worker}/results/{tag}"
    rows = []
    for p in sorted(glob.glob(f"{out_dir}/*/result.json")):
        d = json.load(open(p))
        if d.get("passed") is False:
            continue
        c = d["case"]
        bw = d.get("bandwidth_gb_s_per_rank") or {}
        pb = d.get("profile_breakdown_us") or {}
        kernel_us = (pb.get("kernel_us") or {}).get("p50") or d["slowest_rank_us"]["p50"]
        tot_bw = (bw.get("total") or {}).get("p50") or 0.0
        six_us = (pb.get("six_us") or {}).get("p50") or 0.0
        two_us = (pb.get("two_us") or {}).get("p50") or 0.0
        mesh_us = (pb.get("mesh_us") or {}).get("p50") or 0.0
        clos_us = max(six_us, two_us)
        div = d.get("bandwidth_divisor") or d.get("world") or 64
        ledger = d.get("rank_ledger") or []
        six_b = sum(r.get("clos_six_bytes", 0) for r in ledger) / max(1, div)
        two_b = sum(r.get("clos_two_bytes", 0) for r in ledger) / max(1, div)
        mesh_b = sum(r.get("fullmesh_bytes", 0) for r in ledger) / max(1, div)
        clos_indep = ((six_b + two_b) / (1000.0 * clos_us)) if clos_us > 0 else 0.0
        mesh_indep = (mesh_b / (1000.0 * mesh_us)) if mesh_us > 0 else 0.0
        rows.append(
            f"{tag},{c['group_mode']},{c['row_bytes']},{kernel_us:.2f},"
            f"{tot_bw:.3f},{clos_indep:.3f},{mesh_indep:.3f}"
        )
    return rows


def pick_idle_dual_pod(by_sp):
    py = """
import json, os, subprocess
train_pids = set()
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    pid = int(s)
    try:
        raw = open(f"/proc/{pid}/cmdline", "rb").read()
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]
        if any(os.path.basename(a) == "train.py" for a in argv):
            train_pids.add(pid)
    except Exception:
        pass
p = subprocess.run("npu-smi info 2>/dev/null | awk '/Process id/{f=1;next} f && /^\\| [0-9]/{print $4}'", shell=True, capture_output=True, text=True)
npu_pids = sorted(set(int(x) for x in p.stdout.split() if x.isdigit()))
foreign = [pid for pid in npu_pids if pid not in train_pids]
print("__CHK__" + json.dumps({"foreign": len(foreign), "train": len(train_pids)}))
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    all_names = [w["name"] for w in ALL_WORKERS]
    res = run_group(all_names, lambda w, i: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=30)
    idle_by_sp = {}
    busy = {}
    for sp, wlist in sorted(by_sp.items()):
        idle_by_sp[sp] = []
        for wn in wlist:
            r = res.get(wn) or {}
            info = None
            for ln in (r.get("stdout") or "").splitlines():
                if "__CHK__" in ln:
                    info = json.loads(ln.split("__CHK__", 1)[1])
            if not info or info["foreign"] > 0:
                busy[wn] = info or {"rc": r.get("rc")}
            else:
                idle_by_sp[sp].append(wn)
    sps = sorted(idle_by_sp.keys())
    if len(sps) < 2 or len(idle_by_sp[sps[0]]) < 4 or len(idle_by_sp[sps[1]]) < 4:
        raise RuntimeError(f"not enough idle dual-pod nodes: idle={idle_by_sp} busy={busy}")
    return idle_by_sp[sps[0]][:4], idle_by_sp[sps[1]][:4]


def main():
    t0 = time.monotonic()
    ts = (dt.datetime.utcnow() + dt.timedelta(hours=8)).strftime("%Y%m%d_%H%M%S")
    run_root = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/{ts}_a5_1_stagger_l1"
    os.makedirs(run_root, exist_ok=True)
    sp_map = inspect_superpods()
    by_sp = {}
    for w in ALL_WORKERS:
        sp = sp_map.get(w["name"], "A" if int(w["name"].split("-")[1]) < 8 else "B")
        by_sp.setdefault(sp, []).append(w["name"])
    selected = []
    stopped_nodes = []
    csv_rows = []
    errs = {}
    ok = False
    err_msg = None
    try:
        pod_a, pod_b = pick_idle_dual_pod(by_sp)
        selected = pod_a + pod_b
        prepare_nodes(selected)
        stop_ok, stopped_nodes, stop_det = stop_train_if_running(selected)
        if not stop_ok:
            raise RuntimeError(f"stop_train_if_running failed: {json.dumps(stop_det)[:400]}")

        p2p_modes = ["p2p_1card_uni_tailcqe", "p2p_4card_uni_tailcqe", "p2p_uni_tailcqe"]
        for tag, pair, port in [
            ("p2p_same", [pod_a[0], pod_a[1]], 29500),
            ("p2p_cross", [pod_a[0], pod_b[0]], 29520),
        ]:
            rok, rdiag = run_batch(pair, run_root, tag, port, "clos_only", p2p_modes, [131072])
            if not rok:
                errs[tag] = rdiag
            csv_rows.extend(collect_csv(run_root, pair[0], tag))

        modes_64 = [
            "flat64_tailcqe",
            "stagger4_drain_flat64_tailcqe",
            "clos_r53_47_tailcqe",
            "stagger4_drain_r53_47_tailcqe",
            "split_4same_4cross_tailcqe",
            "opt_3tier_tailcqe",
        ]
        rbs_64 = [5120, 10240, 20480, 40960, 131072]
        rok64, rdiag64 = run_batch(selected, run_root, "m64_fullmesh", 29540, "clos_fullmesh", modes_64, rbs_64)
        if not rok64:
            errs["m64_fullmesh"] = rdiag64
        csv_rows.extend(collect_csv(run_root, selected[0], "m64_fullmesh"))
        ok = len(csv_rows) > 0 and len(errs) == 0
    except Exception as exc:
        err_msg = str(exc)
    finally:
        restore_ok = restore_train(stopped_nodes)
    print("__MA_JSON__" + json.dumps({
        "ok": ok,
        "error": err_msg,
        "errs": errs,
        "sp_groups": {k: v[:4] for k, v in by_sp.items()},
        "selected": selected,
        "run_root": run_root,
        "restore_ok": restore_ok,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "csv": csv_rows,
    }))


if __name__ == "__main__":
    main()
