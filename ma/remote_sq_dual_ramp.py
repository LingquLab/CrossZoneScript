#!/usr/bin/env python3
"""Executed on worker-0: build SDK + urma_bench (5c71c0b5), screen SQ configs on dual-pod, then run dual-pod BS=1024 row_bytes ramp."""
import base64, concurrent.futures, datetime as dt, glob, json, os, subprocess, sys, time

USER = "d00943142"
JOB_NAME = "ma-job-4f641ec7-305a-4eee-9f78-2b663351d044"
REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-5c71c0b5"
INSTALL_DIR = f"{REPO}/install"
BIN_DIR = f"{REPO}/bin"
TRAIN_PY = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py"
TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
TRAIN_BIN = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3"
EID_ROOTINFO = f"/tmp/tilexr/{USER}/{JOB_NAME}/hccl_rootinfo_eid.json"
ALL_WORKERS = json.loads("__WORKERS_JSON_B64__")
W_BY_NAME = {w["name"]: w for w in ALL_WORKERS}
COMM_IP = W_BY_NAME["worker-0"]["ip"]

DUAL_POD = ["worker-0", "worker-1", "worker-2", "worker-3", "worker-8", "worker-9", "worker-10", "worker-11"]


def hb(msg):
    print(f"__HB__ {msg}", flush=True)


def run_on_node(w, cmd, timeout=360):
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


def run_group(wnames, cmd_fn, timeout=360):
    out = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(wnames)) as ex:
        futs = {ex.submit(run_on_node, W_BY_NAME[wn], cmd_fn(wn, idx), timeout): wn for idx, wn in enumerate(wnames)}
        for fut, wn in futs.items():
            try:
                rc, so, se = fut.result()
                out[wn] = {"rc": rc, "stdout": so, "stderr": se}
            except Exception as exc:
                out[wn] = {"rc": -1, "stdout": "", "stderr": str(exc)}
    return out


def build_all():
    if os.access(f"{BIN_DIR}/urma_bench", os.X_OK) and os.path.isfile(f"{BIN_DIR}/urma_coalesce_kernel.o") and (
        os.path.isfile(f"{INSTALL_DIR}/lib64/libtile-comm.so") or os.path.isfile(f"{INSTALL_DIR}/lib/libtile-comm.so")
    ):
        hb("build_cached")
        return
    local_sdk = f"/tmp/tilexr/{USER}/{JOB_NAME}/build-sdk-5c71c0b5"
    local_bench = f"/tmp/tilexr/{USER}/{JOB_NAME}/build-bench-5c71c0b5"
    sh = (
        "set -euo pipefail\n"
        "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
        "export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2\n"
        f'mkdir -p "{local_sdk}" "{local_bench}" "{INSTALL_DIR}.tmp" "{BIN_DIR}.tmp"\n'
        f'cd "{REPO}"\n'
        f'cmake -S . -B "{local_sdk}" '
        f'-DCMAKE_INSTALL_PREFIX="{INSTALL_DIR}.tmp" '
        '-DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DBUILD_TESTING=OFF '
        '-DTILEXR_BUILD_DIAGNOSTICS=ON -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950 '
        f'> "{local_sdk}/build.log" 2>&1\n'
        f'cmake --build "{local_sdk}" -j16 >> "{local_sdk}/build.log" 2>&1\n'
        f'cmake --install "{local_sdk}" >> "{local_sdk}/build.log" 2>&1\n'
        f'rm -rf "{INSTALL_DIR}" && mv "{INSTALL_DIR}.tmp" "{INSTALL_DIR}"\n'
        f'export TILEXR_INSTALL="{INSTALL_DIR}"\n'
        f'cmake -S tools/urma_coalesce_bench -B "{local_bench}" '
        '-DASCEND_HOME_PATH="$ASCEND_HOME_PATH" -DTILEXR_INSTALL="$TILEXR_INSTALL" '
        f'> "{local_bench}/build.log" 2>&1\n'
        f'cmake --build "{local_bench}" --target urma_bench -j16 >> "{local_bench}/build.log" 2>&1\n'
        f'cp "{local_bench}/urma_bench" "{BIN_DIR}.tmp/urma_bench"\n'
        f'cp "{local_bench}/urma_coalesce_kernel.o" "{BIN_DIR}.tmp/urma_coalesce_kernel.o"\n'
        f'rm -rf "{BIN_DIR}" && mv "{BIN_DIR}.tmp" "{BIN_DIR}"\n'
        'echo "__BUILD_OK__"\n'
    )
    b64 = base64.b64encode(sh.encode()).decode("ascii")
    rc, so, se = run_on_node(W_BY_NAME["worker-0"], f"echo '{b64}' | base64 -d | bash", timeout=300)
    if rc != 0 or "__BUILD_OK__" not in so:
        _, tail, _ = run_on_node(W_BY_NAME["worker-0"], f"tail -n 25 '{local_sdk}/build.log' '{local_bench}/build.log' 2>/dev/null || true", timeout=20)
        raise RuntimeError(f"build failed rc={rc}: {tail[-1000:]}")


def prepare_nodes(wnames):
    py = f"""
import json, os
assert os.access({BIN_DIR + '/urma_bench'!r}, os.X_OK)
assert os.path.isfile({BIN_DIR + '/urma_coalesce_kernel.o'!r})
assert os.path.isfile({INSTALL_DIR + '/lib64/libtile-comm.so'!r}) or os.path.isfile({INSTALL_DIR + '/lib/libtile-comm.so'!r})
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


def stop_train_only(wnames):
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
        if any(os.path.basename(a) == "train.py" for a in argv):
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
rem = []
for _ in range(12):
    p2 = subprocess.run("npu-smi info 2>/dev/null | awk '/Process id/{{f=1;next}} f && /^\\| [0-9]/{{print $4}}'", shell=True, capture_output=True, text=True)
    rem = [int(x) for x in p2.stdout.split() if x.isdigit()]
    if not rem:
        break
    time.sleep(1.0)
print("__STOP__" + json.dumps({{"ok": len(rem) == 0, "stopped": len(pids), "remaining": rem}}))
if rem:
    raise SystemExit(1)
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_group(wnames, lambda w, i: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=60)
    ok = True
    for w, r in res.items():
        info = None
        for ln in r["stdout"].splitlines():
            if "__STOP__" in ln:
                info = json.loads(ln.split("__STOP__", 1)[1])
        if not (info and info.get("ok")):
            ok = False
    return ok


def restore_train(wnames):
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
time.sleep(3.5)
alive = sorted({{int(argv[2]) for s in os.listdir("/proc") if s.isdigit()
                 for raw in [open(f"/proc/{{s}}/cmdline", "rb").read()]
                 for argv in [[a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]]
                 if any(TRAIN_PY in a for a in argv) and len(argv) >= 3 and argv[2].isdigit()}})
print("__RESTORE__" + json.dumps({{"ok": len(alive) == 8, "alive": len(alive)}}))
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_group(wnames, lambda w, i: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=60)
    ok = True
    for w, r in res.items():
        info = None
        for ln in r["stdout"].splitlines():
            if "__RESTORE__" in ln:
                info = json.loads(ln.split("__RESTORE__", 1)[1])
        if not (info and info.get("ok")):
            ok = False
    return ok


def run_one_cfg(wnames, run_root, tag, port, qps, row_bytes_list, group_modes, extra_env, timeout_s=240):
    bench_args = [
        "--timeout", "180",
        "--bs", "1024",
        "--row-bytes", *[str(x) for x in row_bytes_list],
        "--qps", qps,
        "--packs", "1", "--batches", "8",
        "--mesh-transports", "urma",
        "--group-modes", *group_modes,
    ]
    env_lines = "\n".join(f'export {k}="{v}"' for k, v in extra_env.items())
    def make_cmd(wname, node_idx):
        out_dir = f"{run_root}/nodes/{wname}/results/{tag}"
        local_tmp = f"/tmp/tilexr/{USER}/{JOB_NAME}/{tag}"
        sh = (
            "set -euo pipefail\n"
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
            "export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2\n"
            f'export LD_LIBRARY_PATH="{INSTALL_DIR}/lib64:{INSTALL_DIR}/lib:${{LD_LIBRARY_PATH:-}}"\n'
            f'export TILEXR_UDMA_ROOTINFO_PATH="{EID_ROOTINFO}"\n'
            f'export PYTHONPYCACHEPREFIX="{local_tmp}/pycache"\n'
            f'export ASCEND_PROCESS_LOG_PATH="{local_tmp}/plog"\n'
            f'export ASCEND_CACHE_PATH="{local_tmp}/jit_cache"\n'
            f'{env_lines}\n'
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
    res = run_group(wnames, make_cmd, timeout=timeout_s)
    ok = all(r["rc"] == 0 and "__DONE__" in r["stdout"] for r in res.values())
    rows = []
    root = f"{run_root}/nodes/worker-0/results/{tag}"
    for p in sorted(glob.glob(root + "/*/result.json")):
        d = json.load(open(p))
        c = d["case"]
        bw = d["bandwidth_gb_s_per_rank"]
        us = d["slowest_rank_us"]
        pb = d.get("profile_breakdown_us") or {}
        def pv(k): return (pb.get(k) or {}).get("p50", 0.0)
        rows.append({
            "tag": tag, "qps": f"{c['six']}:{c['two']}", "mode": c["group_mode"], "rb": c["row_bytes"],
            "kernel_us": round(us["p50"], 2), "tot_bw": round(bw["total"]["p50"], 3),
            "clos_bw": round(bw.get("clos", {}).get("p50", 0.0), 3),
            "six_us": round(pv("six_us"), 2), "two_us": round(pv("two_us"), 2), "mesh_us": round(pv("mesh_us"), 2),
        })
    err = ""
    if not ok:
        # kill any stray urma_bench before next config
        run_group(wnames, lambda w, i: "pkill -9 -f urma_bench 2>/dev/null || true", timeout=20)
        _, tail, _ = run_on_node(W_BY_NAME["worker-0"],
                                 f"grep -E 'ERROR|FAIL' {root}/batches/qp*/rank0.log /tmp/tilexr/{USER}/{JOB_NAME}/{tag}/runner.log 2>/dev/null | tail -n 6 || true", 20)
        err = " | ".join(l.strip() for l in tail.splitlines() if l.strip())[:300]
    return ok, rows, err


SCREEN_CFGS = [
    ("jfs2_ctp_24_8",     "24:8",  {"TILEXR_UDMA_JFS_FLAG": "2",    "TILEXR_UDMA_TP_TYPE": "1", "TILEXR_UDMA_SHARE_TP": "0"}),
    ("jfs6_ooo_24_8",     "24:8",  {"TILEXR_UDMA_JFS_FLAG": "6",    "TILEXR_UDMA_TP_TYPE": "1", "TILEXR_UDMA_SHARE_TP": "0"}),
    ("jfs802_mp_24_8",    "24:8",  {"TILEXR_UDMA_JFS_FLAG": "2050", "TILEXR_UDMA_TP_TYPE": "1", "TILEXR_UDMA_SHARE_TP": "0"}),
    ("jfs806_ooomp_24_8", "24:8",  {"TILEXR_UDMA_JFS_FLAG": "2054", "TILEXR_UDMA_TP_TYPE": "1", "TILEXR_UDMA_SHARE_TP": "0"}),
    ("jfs2_rtp_24_8",     "24:8",  {"TILEXR_UDMA_JFS_FLAG": "2",    "TILEXR_UDMA_TP_TYPE": "0", "TILEXR_UDMA_SHARE_TP": "0"}),
    ("jfs2_sharetp_24_8", "24:8",  {"TILEXR_UDMA_JFS_FLAG": "2",    "TILEXR_UDMA_TP_TYPE": "1", "TILEXR_UDMA_SHARE_TP": "1"}),
    ("jfs2_ctp_36_12",    "36:12", {"TILEXR_UDMA_JFS_FLAG": "2",    "TILEXR_UDMA_TP_TYPE": "1", "TILEXR_UDMA_SHARE_TP": "0"}),
    ("jfs2_ctp_48_16",    "48:16", {"TILEXR_UDMA_JFS_FLAG": "2",    "TILEXR_UDMA_TP_TYPE": "1", "TILEXR_UDMA_SHARE_TP": "0"}),
]

t0 = time.monotonic()
ts = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y%m%d_%H%M%S")
run_root = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/{ts}_sq_dual_ramp"
out = {"ok": False, "run_root": run_root, "screen": [], "screen_errs": {}, "winner": None, "ramp": []}
touched = False
try:
    hb("build_all")
    build_all()
    hb("prepare_nodes")
    prepare_nodes(DUAL_POD)

    hb("stop_train")
    touched = True
    if not stop_train_only(DUAL_POD):
        raise RuntimeError("stop_train_only failed on DUAL_POD")

    best_tag, best_qps, best_env, best_bw = SCREEN_CFGS[0][0], SCREEN_CFGS[0][1], SCREEN_CFGS[0][2], -1.0
    port = 29300
    for tag, qps, env in SCREEN_CFGS:
        hb(f"screen_{tag}")
        ok, rows, err = run_one_cfg(
            DUAL_POD, run_root, f"scr_{tag}", port, qps,
            [5120, 10240], ["flat64_tailcqe", "group32_interleaved_tailcqe"], env, timeout_s=150,
        )
        port += 10
        out["screen"].extend(rows)
        if not ok:
            out["screen_errs"][tag] = err
        else:
            for r in rows:
                if r["rb"] == 10240 and r["mode"] == "group32_interleaved_tailcqe" and r["clos_bw"] > best_bw:
                    best_bw = r["clos_bw"]
                    best_tag, best_qps, best_env = tag, qps, env

    out["winner"] = {"tag": best_tag, "qps": best_qps, "env": best_env, "bf16_clos_bw": best_bw}
    hb(f"ramp_{best_tag}")
    ramp_ok, ramp_rows, ramp_err = run_one_cfg(
        DUAL_POD, run_root, f"ramp_{best_tag}", port + 20, best_qps,
        [5120, 10240, 16384, 20480, 32768, 40960, 65536, 131072],
        ["flat64_tailcqe", "group32_interleaved_tailcqe", "group32_interleaved_rev_tailcqe"],
        best_env, timeout_s=360,
    )
    out["ramp_ok"] = ramp_ok
    out["ramp"] = ramp_rows
    if ramp_err:
        out["ramp_err"] = ramp_err
    out["ok"] = bool(ramp_ok and len(ramp_rows) == 24)
except Exception as exc:
    out["error"] = str(exc)
finally:
    hb("restore_train")
    if touched:
        out["restore_ok"] = restore_train(DUAL_POD)
    else:
        out["restore_ok"] = True
    out["elapsed_s"] = round(time.monotonic() - t0, 2)

print("__MA_JSON__" + json.dumps(out, ensure_ascii=False))
