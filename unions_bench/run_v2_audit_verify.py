import glob, io, json, os, pathlib, re, shutil, subprocess, sys, tarfile

SSH_HOST = "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
SSH_PORT = "31837"
JOB_NAME = "ma-job-438bc214-cfc9-4924-9c12-4203719058b2"
NFS_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_unions_bench"
NFS_INSTALL = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr_unions_v1"
RUN_DIR = f"/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261231_144401_{JOB_NAME}"
TMP_ROOT = f"/tmp/tilexr/admin/{JOB_NAME}"


def clean(s):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s.replace("\r\n", "\n").replace("\r", "\n"))


def find_key():
    home = os.path.expanduser("~")
    for k in sorted(glob.glob(os.path.join(home, ".ssh", "*public_huabei3_fp8*"))):
        if not k.endswith(".pub") and os.path.isfile(k):
            return k
    raise RuntimeError("SSH key not found")


def ssh_base(key_path):
    return [
        shutil.which("ssh"),
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=12",
        "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=30",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-i", key_path, "-p", SSH_PORT, SSH_HOST,
    ]


def run(cmd, timeout=520, stdin_bytes=None):
    p = subprocess.run(cmd, input=stdin_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    return p.returncode, clean(p.stdout.decode("utf-8", "replace")), clean(p.stderr.decode("utf-8", "replace"))


def main():
    key_path = find_key()

    # 0. Quick connectivity check (in case the 4h ModelArts job has stopped)
    try:
        rc, so, se = run(ssh_base(key_path) + ["echo SSH_ALIVE"], timeout=20)
    except Exception as e:
        print("JOB_UNREACHABLE=" + json.dumps({"reachable": False, "err": str(e)[:200]}))
        return
    if rc != 0 or "SSH_ALIVE" not in so:
        print("JOB_UNREACHABLE=" + json.dumps({"reachable": False, "rc": rc, "se": se[-250:]}))
        return

    # 1. Sync updated tools/unions_bench & build normal + optional SIMT binary
    bench_src = pathlib.Path(__file__).resolve().parent / "src"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for root, _, files in os.walk(bench_src):
            rel = pathlib.Path(root).relative_to(bench_src)
            for fn in files:
                full = pathlib.Path(root) / fn
                tf.add(full, arcname=(rel / fn).as_posix())

    build_sh = (
        f"set -euo pipefail; "
        f"tar -xzf - -C {NFS_REPO}/tools/unions_bench; "
        f"export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2; "
        f"export TILEXR_SOC_NAME=Ascend950; "
        f"cd {NFS_REPO}; source scripts/common_env.sh; "
        f"mkdir -p {TMP_ROOT}/build_bench_v2; "
        f"cmake -S {NFS_REPO}/tools/unions_bench -B {TMP_ROOT}/build_bench_v2 "
        f"-DCMAKE_INSTALL_PREFIX={NFS_INSTALL} -DTILEXR_INSTALL_PREFIX={NFS_INSTALL} "
        f"-DTILEXR_UNIONS_AICORE_ARCH=dav-c310-vec > {TMP_ROOT}/build_v2.log 2>&1; "
        f"cmake --build {TMP_ROOT}/build_bench_v2 -j 16 >> {TMP_ROOT}/build_v2.log 2>&1; "
        f"cmake --install {TMP_ROOT}/build_bench_v2 >> {TMP_ROOT}/build_v2.log 2>&1; "
        f"echo BUILD_V2_OK; "
        f"mkdir -p {TMP_ROOT}/build_bench_simt; "
        f"if cmake -S {NFS_REPO}/tools/unions_bench -B {TMP_ROOT}/build_bench_simt "
        f"-DCMAKE_INSTALL_PREFIX={NFS_INSTALL}_simt -DTILEXR_INSTALL_PREFIX={NFS_INSTALL} "
        f"-DTILEXR_UNIONS_ENABLE_SIMT=ON -DTILEXR_UNIONS_AICORE_ARCH=dav-c310-vec > {TMP_ROOT}/build_simt.log 2>&1 "
        f"&& cmake --build {TMP_ROOT}/build_bench_simt -j 16 >> {TMP_ROOT}/build_simt.log 2>&1 "
        f"&& cmake --install {TMP_ROOT}/build_bench_simt >> {TMP_ROOT}/build_simt.log 2>&1; "
        f"then echo BUILD_SIMT_OK; else echo BUILD_SIMT_FAIL; tail -n 25 {TMP_ROOT}/build_simt.log; fi"
    )
    rc, so, se = run(ssh_base(key_path) + [f"bash -c '{build_sh}'"], timeout=150, stdin_bytes=buf.getvalue())
    if rc != 0 or "BUILD_V2_OK" not in so:
        # Grab build_v2.log tail for immediate diagnosis
        _, blog, _ = run(ssh_base(key_path) + [f"tail -n 45 {TMP_ROOT}/build_v2.log"], timeout=20)
        sys.stderr.write(f"build v2 failed rc={rc}\nlog={blog[-1200:]}\nse={se[-400:]}\n")
        sys.exit(2)
    simt_ok = ("BUILD_SIMT_OK" in so)

    remote_runner = r'''#!/usr/bin/env python3
import concurrent.futures, json, os, re, socket, subprocess, sys, threading, time

NFS_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_unions_bench"
NFS_INSTALL = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr_unions_v1"
BIN_MAIN = f"{NFS_INSTALL}/bin/tilexr_unions_bench"
BIN_SIMT = f"{NFS_INSTALL}_simt/bin/tilexr_unions_bench"
HAS_SIMT = os.path.isfile(BIN_SIMT)
RUN_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261231_144401_ma-job-438bc214-cfc9-4924-9c12-4203719058b2"

sys.path.insert(0, f"{NFS_REPO}/tools/unions_bench/scripts")
import gen_traffic_plans as g

hosts = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
ips = [socket.gethostbyname(h) for h in hosts]

def probe_worker(idx):
    ip = ips[idx]
    sh_cmd = "PATH=$PATH:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/local/Ascend/driver/tools; npu-smi info 2>&1"
    try:
        if idx == 0:
            p = subprocess.run(["bash", "-c", sh_cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=12)
        else:
            p = subprocess.run(
                ["ssh", "-n", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                 "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                 "-p", "2222", ip, sh_cmd],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15
            )
        idle_devs = sorted(set(int(m) for m in re.findall(r"No running processes found in NPU (\d+)", p.stdout)))
        return {"idx": idx, "ip": ip, "idle": idle_devs}
    except Exception as e:
        return {"idx": idx, "ip": ip, "idle": [], "err": str(e)[:80]}

with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    scan = list(ex.map(probe_worker, range(len(ips))))

idle_map = {f"w{w['idx']}": len(w["idle"]) for w in scan}
cab0_full = [w for w in scan[:8] if len(w["idle"]) == 8]
cab1_full = [w for w in scan[8:] if len(w["idle"]) == 8]

if len(cab0_full) < 2:
    print("AUDIT_BUSY=" + json.dumps({"idle_map": idle_map, "has_simt": HAS_SIMT}, ensure_ascii=False))
    sys.exit(0)

plan_dir = f"{RUN_DIR}/summary/audit_v2_plans"
out_base = f"{RUN_DIR}/summary/audit_v2"
os.makedirs(plan_dir, exist_ok=True)
os.makedirs(out_base, exist_ok=True)
ld_path = f"{NFS_INSTALL}/lib64:{NFS_INSTALL}/lib:/usr/local/Ascend/driver/lib64/driver:" + os.environ.get("LD_LIBRARY_PATH", "")

def refresh_nfs(use_nodes):
    def _ls(w):
        if w["idx"] == 0:
            return
        subprocess.run(
            ["ssh", "-n", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
             "-p", "2222", w["ip"], f"ls {plan_dir} {NFS_INSTALL}/bin >/dev/null 2>&1 || true"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15
        )
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, len(use_nodes))) as ex:
        list(ex.map(_ls, use_nodes))

def sample_all16_ports(node, dev_id=0, duration_ms=1000):
    res = {}
    for u_id in (0, 1):
        parts = []
        for pid in range(8):
            parts.append(
                f"(out=$(hccn_tool -g -bandwidth -i {dev_id} -u {u_id} -p {pid} -time {duration_ms} 2>&1 | tr '\\n' ' '); "
                f"echo \"BW {u_id}/{pid} $out\") &"
            )
        cmd_str = "PATH=$PATH:/usr/local/Ascend/driver/tools; " + " ".join(parts) + " wait"
        if node["idx"] == 0:
            p = subprocess.run(["bash", "-c", cmd_str], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20)
        else:
            p = subprocess.run(
                ["ssh", "-n", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                 "-p", "2222", node["ip"], cmd_str],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20
            )
        for ln in (p.stdout + "\n" + p.stderr).splitlines():
            if ln.startswith("BW "):
                toks = ln.split(None, 2)
                if len(toks) >= 3:
                    up, body = toks[1], toks[2]
                    tx_m = re.search(r"TX[^0-9]*([0-9]+\.[0-9]+|[0-9]+)", body)
                    rx_m = re.search(r"RX[^0-9]*([0-9]+\.[0-9]+|[0-9]+)", body)
                    if tx_m or rx_m:
                        tx_v = float(tx_m.group(1)) if tx_m else 0.0
                        rx_v = float(rx_m.group(1)) if rx_m else 0.0
                        if tx_v > 0.1 or rx_v > 0.1:
                            res[up] = {"tx": tx_v, "rx": rx_v}
    return res

def run_case(idx, pb, use_nodes, extra_env=None, verify=False, clock_sync=False, sample_hccn=False, use_simt=False, timeout_s=75):
    pb.write(plan_dir)
    refresh_nfs(use_nodes)
    case_out = f"{out_base}/{pb.name}"
    os.makedirs(case_out, exist_ok=True)
    host_spec = ",".join(f"{w['ip']}:8" for w in use_nodes)
    np = len(use_nodes) * 8
    comm_host = use_nodes[0]["ip"]
    port = 18100 + idx
    bin_use = BIN_SIMT if (use_simt and HAS_SIMT) else BIN_MAIN

    env = os.environ.copy()
    env["LD_LIBRARY_PATH"] = ld_path
    env["ASCEND_HOME_PATH"] = "/usr/local/Ascend/cann-9.2.2"
    env["TILEXR_COMM_ID"] = f"{comm_host}:{port}"
    env["TILEXR_ENABLE_UDMA"] = "1" if pb.is_urma else "0"
    x_vars = ["-x", "LD_LIBRARY_PATH", "-x", "ASCEND_HOME_PATH", "-x", "TILEXR_COMM_ID", "-x", "TILEXR_ENABLE_UDMA"]
    if pb.is_urma and pb.use_shared_qp:
        env["TILEXR_UDMA_SHARED_QP_COUNT"] = str(pb.qp_6p + pb.qp_2p)
        env["TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"] = str(pb.qp_6p)
        x_vars += ["-x", "TILEXR_UDMA_SHARED_QP_COUNT", "-x", "TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"]
    if extra_env:
        for k, v in extra_env.items():
            env[k] = str(v)
            if k not in ("TILEXR_UDMA_SHARED_QP_COUNT", "TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"):
                x_vars += ["-x", k]

    cmd = [
        "timeout", "--signal=TERM", "--kill-after=5", str(timeout_s),
        "/usr/local/openmpi/bin/mpirun", "--allow-run-as-root",
        "--mca", "routed", "direct",
        "--mca", "plm_rsh_args", "-p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null",
        "--map-by", "ppr:8:node",
        "-H", host_spec, "-np", str(np),
        *x_vars,
        bin_use, "--plan", f"{plan_dir}/{pb.name}.plan", "--output-dir", case_out,
    ]
    if verify:
        cmd.append("--verify")
    if clock_sync:
        cmd.append("--clock-sync")

    t0 = time.time()
    hccn_res = {}
    if not sample_hccn:
        p = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        so = p.stdout.decode("utf-8", "replace")
        rc = p.returncode
    else:
        proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        so_lines = []
        triggered = threading.Event()
        def reader():
            for raw in iter(proc.stdout.readline, b""):
                ln = raw.decode("utf-8", "replace")
                so_lines.append(ln)
                if not triggered.is_set() and "TILEXR_UNIONS_KERNEL_START" in ln:
                    triggered.set()
        th = threading.Thread(target=reader, daemon=True)
        th.start()
        triggered.wait(timeout=25.0)
        time.sleep(0.25)
        if proc.poll() is None:
            hccn_res = sample_all16_ports(use_nodes[0], dev_id=0, duration_ms=1000)
        rc = proc.wait(timeout=timeout_s + 15)
        th.join(timeout=5)
        so = "".join(so_lines)

    dt = time.time() - t0
    rows = []
    for ln in so.splitlines():
        if ln.startswith("TILEXR_UNIONS_BENCH "):
            try:
                rows.append(json.loads(ln[len("TILEXR_UNIONS_BENCH "):]))
            except Exception:
                pass
    recv_rows = [r for r in rows if r.get("recv_bytes_per_round", 0) > 0]
    spans = [r.get("span_goodput_GBps", r["e2e_goodput_GBps_median"]) for r in recv_rows]
    meds = [r["e2e_goodput_GBps_median"] for r in recv_rows]
    walls = [r.get("wall_goodput_GBps", 0.0) for r in recv_rows]
    p50s = [r["p50_us"] for r in recv_rows]
    p99s = [r["p99_us"] for r in recv_rows]
    slips = sum(r.get("missed_ticks", 0) for r in recv_rows)
    verify_ok = all(r.get("data_verify_pass", False) for r in rows) if rows else False
    rec = {
        "name": pb.name,
        "np": np,
        "rc": rc,
        "sec": round(dt, 2),
        "verify": verify_ok,
        "sum_GBps": round(sum(spans), 2),
        "avg_GBps": round(sum(spans) / len(spans), 2) if spans else 0.0,
        "med_avg_GBps": round(sum(meds) / len(meds), 2) if meds else 0.0,
        "wall_avg_GBps": round(sum(walls) / len(walls), 2) if walls else 0.0,
        "min_GBps": round(min(spans), 2) if spans else 0.0,
        "max_GBps": round(max(spans), 2) if spans else 0.0,
        "p50_med_us": round(sorted(p50s)[len(p50s)//2], 1) if p50s else 0.0,
        "p99_max_us": round(max(p99s), 1) if p99s else 0.0,
        "missed_ticks": slips,
    }
    if hccn_res:
        rec["hccn_active_ports"] = hccn_res
    if len(recv_rows) <= 10:
        rec["per_recv"] = {r["rank"]: round(r.get("span_goodput_GBps", r["e2e_goodput_GBps_median"]), 2) for r in recv_rows}
    if rc != 0:
        rec["err"] = so[-350:]
    print(f"PROGRESS {idx+1} {pb.name} rc={rc} sum={rec['sum_GBps']} avg={rec['avg_GBps']} med={rec['med_avg_GBps']} ports={len(hccn_res)}", flush=True)
    return rec

def build_balanced_a2a(name, bk, rank_size, msg_per_peer, max_mem_cores=44,
                       pacing="CONTINUOUS", warmup=20, measured=100, window=10, period_ns=4000000, guard_ns=300000, ratio="1:1"):
    is_u = bk.startswith("URMA")
    pb = g.PlanBuilder(name=name, stage="audit_v2", pattern=name, backend=bk, rank_size=rank_size,
        pacing=pacing, card_class_tag="MIX", intra_inter_ratio=ratio,
        use_shared_qp=1 if is_u else 0, qp_6p=16 if is_u else 0, qp_2p=8 if is_u else 0,
        max_send_cores=24 if is_u else max_mem_cores,
        warmup_rounds=warmup, measured_rounds=measured, window_rounds=window,
        period_ns=period_ns, guard_ns=guard_ns)
    half = rank_size // 2
    for src in range(rank_size):
        # Interleave intra-cab and inter-cab peers evenly so every QP gets a balanced mix!
        intra_dsts = [d for d in range(rank_size) if (d // 8 != src // 8) and ((d < half) == (src < half))]
        inter_dsts = [d for d in range(rank_size) if (d < half) != (src < half)]
        dsts = []
        i, j = 0, 0
        while i < len(intra_dsts) or j < len(inter_dsts):
            if i < len(intra_dsts):
                dsts.append(intra_dsts[i]); i += 1
            if j < len(inter_dsts):
                dsts.append(inter_dsts[j]); j += 1
        if is_u:
            for idx_d, dst in enumerate(dsts):
                q6 = (src + idx_d) % 16
                q2 = 16 + ((src + idx_d) % 8)
                pb.add_clos_split_flow(src, dst, msg_per_peer, (3, 1), (q6, 1), (q2, 1), 1, 1)
        else:
            cores_per = max(1, min(4, max_mem_cores // max(1, len(dsts))))
            for dst in dsts:
                pb.add_flow(src, dst, msg_per_peer, core_count=cores_per)
    return pb

results = []
cidx = 0
nodes2 = cab0_full[:2]

# ================= PART 1: MEM True Single-Card Limit Audit (4 Quadrants + 1->8 + FORCE_CLOS + hccn_tool!) =================
# 1A. 4-Quadrant check: A->A (0->8), A->B (0->12), B->A (4->8), B->B (4->12) with 4-Buffer Persistent Ring!
for tag, s, d in [("A2A_0_8", 0, 8), ("A2B_0_12", 0, 12), ("B2A_4_8", 4, 8), ("B2B_4_12", 4, 12)]:
    pb = g.PlanBuilder(name=f"M1_mem_{tag}_c32", stage="audit_v2", pattern=tag, backend="MEM_WRITE",
        rank_size=16, card_class_tag=tag[:3], intra_inter_ratio="1:0",
        use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=32,
        warmup_rounds=20, measured_rounds=100, window_rounds=10)
    pb.add_flow(s, d, 32 * 1024 * 1024, core_count=32)
    results.append(run_case(cidx, pb, nodes2, verify=(tag == "A2A_0_8"))); cidx += 1

# 1B. CRITICAL: MEM 1-to-8 (rank 0 -> ALL 8 cards 8..15 in Box 1!) c48 + REAL hccn_tool all 16 ports!
pb = g.PlanBuilder(name="M2_mem_1to8_box1_c48_hccn", stage="audit_v2", pattern="mem_1to8_box1",
    backend="MEM_WRITE", rank_size=16, card_class_tag="A", intra_inter_ratio="1:0",
    use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=48,
    warmup_rounds=40, measured_rounds=8000, window_rounds=1000)
for d in range(8, 16):
    pb.add_flow(0, d, 12 * 1024 * 1024, core_count=6)
results.append(run_case(cidx, pb, nodes2, sample_hccn=True)); cidx += 1

# 1C. Same 1-to-8 with TILEXR_IPC_FORCE_CLOS=1!
pb = g.PlanBuilder(name="M2_mem_1to8_box1_FORCE_CLOS", stage="audit_v2", pattern="mem_1to8_force_clos",
    backend="MEM_WRITE", rank_size=16, card_class_tag="A", intra_inter_ratio="1:0",
    use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=48,
    warmup_rounds=20, measured_rounds=100, window_rounds=10)
for d in range(8, 16):
    pb.add_flow(0, d, 12 * 1024 * 1024, core_count=6)
results.append(run_case(cidx, pb, nodes2, extra_env={"TILEXR_IPC_FORCE_CLOS": "1"})); cidx += 1

# 1D. MEM 0->8 with REAL hccn_tool all 16 ports (to see exact active ports of A->A!)
pb = g.PlanBuilder(name="M2_mem_0_8_c32_hccn", stage="audit_v2", pattern="mem_0_8_hccn",
    backend="MEM_WRITE", rank_size=16, card_class_tag="A", intra_inter_ratio="1:0",
    use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=32,
    warmup_rounds=40, measured_rounds=12000, window_rounds=1000)
pb.add_flow(0, 8, 64 * 1024 * 1024, core_count=32)
results.append(run_case(cidx, pb, nodes2, sample_hccn=True)); cidx += 1

# 1E. URMA 0->8 (16+8) with REAL hccn_tool all 16 ports!
pb = g.PlanBuilder(name="U1_urma_0_8_16p8_hccn", stage="audit_v2", pattern="urma_0_8_hccn",
    backend="URMA_PUT", rank_size=16, card_class_tag="A", intra_inter_ratio="1:0",
    use_shared_qp=1, qp_6p=16, qp_2p=8, max_send_cores=24,
    warmup_rounds=40, measured_rounds=10500, window_rounds=500)
pb.add_clos_split_flow(0, 8, 112 * 1024 * 1024, (3, 1), (0, 16), (16, 8), 16, 8)
results.append(run_case(cidx, pb, nodes2, sample_hccn=True)); cidx += 1

# 1F. Cross-Cab MEM 1-to-16 (0 -> Box1 8..15 + Box8 16..23) & pure inter 4-buf c48!
if len(cab1_full) >= 1:
    nodes3 = [cab0_full[0], cab0_full[1], cab1_full[0]]
    pb = g.PlanBuilder(name="M3_mem_inter_0_16_4buf_c48", stage="audit_v2", pattern="mem_inter_4buf",
        backend="MEM_WRITE", rank_size=24, card_class_tag="A", intra_inter_ratio="0:1",
        use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=48,
        warmup_rounds=20, measured_rounds=100, window_rounds=10)
    pb.add_flow(0, 16, 64 * 1024 * 1024, core_count=48)
    results.append(run_case(cidx, pb, nodes3)); cidx += 1

    pb = g.PlanBuilder(name="M3_mem_1to16_cross_c48_hccn", stage="audit_v2", pattern="mem_1to16_cross",
        backend="MEM_WRITE", rank_size=24, card_class_tag="A", intra_inter_ratio="1:1",
        use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=48,
        warmup_rounds=40, measured_rounds=8000, window_rounds=1000)
    for d in list(range(8, 16)) + list(range(16, 24)):
        pb.add_flow(0, d, 7 * 1024 * 1024, core_count=3)
    results.append(run_case(cidx, pb, nodes3, sample_hccn=True)); cidx += 1

    pb = g.PlanBuilder(name="M3_mem_1to16_B_cross_c48", stage="audit_v2", pattern="mem_1to16_B_cross",
        backend="MEM_WRITE", rank_size=24, card_class_tag="B", intra_inter_ratio="1:1",
        use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=48,
        warmup_rounds=20, measured_rounds=100, window_rounds=10)
    for d in list(range(8, 16)) + list(range(16, 24)):
        pb.add_flow(4, d, 7 * 1024 * 1024, core_count=3)
    results.append(run_case(cidx, pb, nodes3)); cidx += 1

# ================= PART 2: Re-test Split-64P with Coalesced URMA Doorbell, 44-Core 4-Buf MEM, Balanced QPs & Zero-Slip Burst =================
if len(cab0_full) >= 4 and len(cab1_full) >= 4:
    split64 = cab0_full[:4] + cab1_full[:4]
    for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
        for sz_kb, m_rds, w_rds in [(64, 1000, 100), (256, 400, 40), (1024, 120, 12)]:
            pb = build_balanced_a2a(f"V2_{bk_tag}_split64p_S{sz_kb}K_cont", bk_name, 64, sz_kb * 1024,
                max_mem_cores=44, warmup=20, measured=m_rds, window=w_rds)
            results.append(run_case(cidx, pb, split64, verify=(sz_kb == 64))); cidx += 1
        # Zero-slip ALIGNED_BURST (period=4ms, guard=300us)
        for sz_kb in (64, 1024):
            pb = build_balanced_a2a(f"V2_{bk_tag}_split64p_S{sz_kb}K_burst", bk_name, 64, sz_kb * 1024,
                max_mem_cores=44, pacing="ALIGNED_BURST", warmup=4, measured=20, window=1,
                period_ns=4000000, guard_ns=300000)
            results.append(run_case(cidx, pb, split64, clock_sync=True)); cidx += 1

    # Also test SIMT vs 4-Buf MTE on Split-64P S64K MEM if SIMT compiled!
    if HAS_SIMT:
        pb = build_balanced_a2a("V2_mem_SIMT_split64p_S64K_cont", "MEM_WRITE", 64, 64 * 1024,
            max_mem_cores=44, warmup=20, measured=1000, window=100)
        pb.simt_threshold_bytes = 65536
        results.append(run_case(cidx, pb, split64, use_simt=True)); cidx += 1

summary = {
    "idle_map": idle_map,
    "has_simt": HAS_SIMT,
    "cases": results,
}
with open(f"{RUN_DIR}/summary/audit_v2_results.json", "w", encoding="utf-8") as fp:
    json.dump(summary, fp, indent=2, ensure_ascii=False)
print("AUDIT_V2_SUMMARY=" + json.dumps(summary, ensure_ascii=False))
'''

    rc, so, se = run(
        ssh_base(key_path) + [
            f"bash -c 'set -euo pipefail; cat > {TMP_ROOT}/run_v2_audit_verify.py; chmod +x {TMP_ROOT}/run_v2_audit_verify.py; echo RUNNER_OK'"
        ],
        timeout=30,
        stdin_bytes=remote_runner.encode("utf-8"),
    )
    if rc != 0 or "RUNNER_OK" not in so:
        sys.stderr.write(f"runner upload failed rc={rc} se={se[-400:]}\n")
        sys.exit(3)

    exec_cmd = ssh_base(key_path) + [
        f"bash -c '"
        f"set -euo pipefail; "
        f"export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2; "
        f"export TILEXR_SOC_NAME=Ascend950; "
        f"cd {NFS_REPO}; source scripts/common_env.sh; "
        f"python3 -u {TMP_ROOT}/run_v2_audit_verify.py'"
    ]
    rc, so, se = run(exec_cmd, timeout=540)
    if rc != 0:
        sys.stderr.write(f"audit_v2 rc={rc}\nso={so[-1500:]}\nse={se[-1000:]}\n")
        sys.exit(rc)

    for ln in reversed(so.splitlines()):
        if ln.startswith(("AUDIT_V2_SUMMARY=", "AUDIT_BUSY=", "JOB_UNREACHABLE=")):
            print(ln[:60000])
            return
    sys.stderr.write("no summary line\n" + so[-1500:] + "\n")
    sys.exit(5)


if __name__ == "__main__":
    main()
