import glob, json, os, re, shutil, subprocess, sys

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
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=10",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-i", key_path, "-p", SSH_PORT, SSH_HOST,
    ]


def run(cmd, timeout=520, stdin_bytes=None):
    p = subprocess.run(cmd, input=stdin_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    return p.returncode, clean(p.stdout.decode("utf-8", "replace")), clean(p.stderr.decode("utf-8", "replace"))


def main():
    key_path = find_key()

    remote_runner = r'''#!/usr/bin/env python3
import concurrent.futures, json, os, re, socket, subprocess, sys, threading, time

NFS_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_unions_bench"
NFS_INSTALL = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr_unions_v1"
RUN_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261231_144401_ma-job-438bc214-cfc9-4924-9c12-4203719058b2"
BIN = f"{NFS_INSTALL}/bin/tilexr_unions_bench"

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
    print("DEEP_BUSY=" + json.dumps({"idle_map": idle_map}, ensure_ascii=False))
    sys.exit(0)

# Pick up to 5 fully-idle boxes in Cab0 (prefer w0 as rank 0..7 so hccn_tool runs locally)
nodes5 = cab0_full[:min(5, len(cab0_full))]
nodes2 = nodes5[:2]
n5_ranks = len(nodes5) * 8

def run_on_node(node, cmd_str, timeout=25):
    if node["idx"] == 0:
        p = subprocess.run(["bash", "-c", cmd_str], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
    else:
        p = subprocess.run(
            ["ssh", "-n", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
             "-p", "2222", node["ip"], cmd_str],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout
        )
    return p.stdout + "\n" + p.stderr

plan_dir = f"{RUN_DIR}/summary/deep_plans"
out_base = f"{RUN_DIR}/summary/deep"
os.makedirs(plan_dir, exist_ok=True)
os.makedirs(out_base, exist_ok=True)

ld_path = f"{NFS_INSTALL}/lib64:{NFS_INSTALL}/lib:/usr/local/Ascend/driver/lib64/driver:" + os.environ.get("LD_LIBRARY_PATH", "")

def sample_hccn_plane(node, dev_id, u_id, duration_ms=1500):
    parts = []
    for pid in range(8):
        parts.append(
            f"(out=$(hccn_tool -g -bandwidth -i {dev_id} -u {u_id} -p {pid} -time {duration_ms} 2>&1 | tr '\\n' ' '); "
            f"echo \"BW {u_id}/{pid} $out\") &"
        )
    cmd_str = "PATH=$PATH:/usr/local/Ascend/driver/tools; " + " ".join(parts) + " wait"
    s_out = run_on_node(node, cmd_str, timeout=25)
    res = {}
    for ln in s_out.splitlines():
        if ln.startswith("BW "):
            toks = ln.split(None, 2)
            if len(toks) >= 3:
                up, body = toks[1], toks[2]
                tx_m = re.search(r"TX[^0-9]*([0-9]+\.[0-9]+|[0-9]+)", body)
                rx_m = re.search(r"RX[^0-9]*([0-9]+\.[0-9]+|[0-9]+)", body)
                if tx_m or rx_m:
                    res[up] = {"tx": float(tx_m.group(1)) if tx_m else 0.0, "rx": float(rx_m.group(1)) if rx_m else 0.0}
                else:
                    res[up] = body[:70]
    return res

def run_case(idx, pb, use_nodes, extra_env=None, verify=False, hccn_u=None, hccn_dev=0, timeout_s=120):
    pb.write(plan_dir)
    for w in use_nodes:
        if w["idx"] != 0:
            subprocess.run(
                ["ssh", "-n", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                 "-p", "2222", w["ip"], f"ls {plan_dir} {NFS_INSTALL}/bin >/dev/null 2>&1 || true"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15
            )
    case_out = f"{out_base}/{pb.name}"
    os.makedirs(case_out, exist_ok=True)
    host_spec = ",".join(f"{w['ip']}:8" for w in use_nodes)
    np = len(use_nodes) * 8
    comm_host = use_nodes[0]["ip"]
    port = 14100 + idx

    env = os.environ.copy()
    env["LD_LIBRARY_PATH"] = ld_path
    env["ASCEND_HOME_PATH"] = "/usr/local/Ascend/cann-9.2.2"
    env["TILEXR_COMM_ID"] = f"{comm_host}:{port}"
    env["TILEXR_ENABLE_UDMA"] = "1" if pb.is_urma else "0"
    x_vars = ["-x", "LD_LIBRARY_PATH", "-x", "ASCEND_HOME_PATH", "-x", "TILEXR_COMM_ID", "-x", "TILEXR_ENABLE_UDMA"]
    if pb.is_urma and pb.use_shared_qp:
        tot_qp = extra_env.get("TILEXR_UDMA_SHARED_QP_COUNT", str(pb.qp_6p + pb.qp_2p)) if extra_env else str(pb.qp_6p + pb.qp_2p)
        six_qp = extra_env.get("TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT", str(pb.qp_6p)) if extra_env else str(pb.qp_6p)
        env["TILEXR_UDMA_SHARED_QP_COUNT"] = tot_qp
        env["TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"] = six_qp
        x_vars += ["-x", "TILEXR_UDMA_SHARED_QP_COUNT", "-x", "TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"]
    if extra_env:
        for k, v in extra_env.items():
            if k not in ("TILEXR_UDMA_SHARED_QP_COUNT", "TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"):
                env[k] = str(v)
                x_vars += ["-x", k]

    cmd = [
        "/usr/local/openmpi/bin/mpirun", "--allow-run-as-root",
        "--mca", "routed", "direct",
        "--mca", "plm_rsh_args", "-p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null",
        "--map-by", "ppr:8:node",
        "-H", host_spec, "-np", str(np),
        *x_vars,
        BIN, "--plan", f"{plan_dir}/{pb.name}.plan", "--output-dir", case_out,
    ]
    if verify:
        cmd.append("--verify")

    t0 = time.time()
    hccn_res = {}
    if hccn_u is None:
        p = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout_s)
        so = p.stdout.decode("utf-8", "replace")
        se = p.stderr.decode("utf-8", "replace")
        rc = p.returncode
    else:
        proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        so_lines = []
        triggered = threading.Event()
        def reader():
            for raw in iter(proc.stdout.readline, b""):
                ln = raw.decode("utf-8", "replace")
                so_lines.append(ln)
                if not triggered.is_set() and ("TileXRCommInit 0/" in ln or "Shared QP layout:" in ln):
                    triggered.set()
        th = threading.Thread(target=reader, daemon=True)
        th.start()
        # Wait up to 25s for rank 0 init complete, then sample immediately during kernel steady state
        triggered.wait(timeout=25.0)
        time.sleep(0.5)
        if proc.poll() is None:
            hccn_res = sample_hccn_plane(use_nodes[0], hccn_dev, hccn_u, duration_ms=1500)
        rc = proc.wait(timeout=timeout_s)
        th.join(timeout=5)
        so = "".join(so_lines)
        se = ""

    dt = time.time() - t0
    rows = []
    for ln in so.splitlines():
        if ln.startswith("TILEXR_UNIONS_BENCH "):
            try:
                rows.append(json.loads(ln[len("TILEXR_UNIONS_BENCH "):]))
            except Exception:
                pass
    recv_rows = [r for r in rows if r.get("recv_bytes_per_round", 0) > 0]
    span_sum = round(sum(r.get("span_goodput_GBps", r["e2e_goodput_GBps_median"]) for r in recv_rows), 2)
    med_sum = round(sum(r["e2e_goodput_GBps_median"] for r in recv_rows), 2)
    per_recv = {r["rank"]: round(r.get("span_goodput_GBps", r["e2e_goodput_GBps_median"]), 2) for r in recv_rows}
    verify_ok = all(r.get("data_verify_pass", False) for r in rows) if rows else False
    rec = {
        "name": pb.name,
        "rc": rc,
        "sec": round(dt, 2),
        "verify": verify_ok,
        "span_sum_GBps": span_sum,
        "med_sum_GBps": med_sum,
        "per_recv_span": per_recv,
    }
    if hccn_res:
        rec["hccn_ports"] = hccn_res
    if rc != 0:
        rec["err"] = (se + "\n" + so)[-450:]
    print(f"PROGRESS {idx+1} {pb.name} rc={rc} span={span_sum} GB/s hccn={bool(hccn_res)}", flush=True)
    return rec

results = []
cidx = 0

# ================= PART A: URMA Ceiling, QP Sweep, 39-QP Joint, Physical u=1 Ports (16P: nodes2) =================
# A1. Shared QP sweep: 8+4, 12+4, 16+8, 16+16, 24+8 (intra 0 -> 8, 64 MiB)
for qp6, qp2 in ((8, 4), (12, 4), (16, 8), (16, 16), (24, 8)):
    pb = g.PlanBuilder(name=f"A_urma_sqp_{qp6}p{qp2}_intra", stage="deep", pattern="urma_sqp_sweep",
        backend="URMA_PUT", rank_size=16, card_class_tag="A", intra_inter_ratio="1:0",
        use_shared_qp=1, qp_6p=qp6, qp_2p=qp2, max_send_cores=qp6 + qp2,
        warmup_rounds=6, measured_rounds=60, window_rounds=10)
    pb.add_clos_split_flow(0, 8, 64 * 1024 * 1024, (3, 1), (0, qp6), (qp6, qp2), qp6, qp2)
    results.append(run_case(cidx, pb, nodes2, verify=(qp6 == 16 and qp2 == 8))); cidx += 1

# A2. URMA 16+8 physical u=1 (8 Clos ports) verification: 112 MiB x 10500 rounds (~2.8s steady)
pb = g.PlanBuilder(name="A_urma_16p8_phys_u1", stage="deep", pattern="urma_phys_u1",
    backend="URMA_PUT", rank_size=16, card_class_tag="A", intra_inter_ratio="1:0",
    use_shared_qp=1, qp_6p=16, qp_2p=8, max_send_cores=24,
    warmup_rounds=20, measured_rounds=10500, window_rounds=500)
pb.add_clos_split_flow(0, 8, 112 * 1024 * 1024, (3, 1), (0, 16), (16, 8), 16, 8)
results.append(run_case(cidx, pb, nodes2, hccn_u=1, hccn_dev=0)); cidx += 1

# A3. URMA 39-QP Grouped (16 Clos6 + 16 Clos2 + 7 FM Direct): FM7 only & FM7+Clos Joint!
pb = g.PlanBuilder(name="A_urma_39qp_fm7_only", stage="deep", pattern="urma_fm7",
    backend="URMA_PUT", rank_size=16, card_class_tag="A", intra_inter_ratio="1:0",
    use_shared_qp=1, qp_6p=16, qp_2p=23, max_send_cores=39,
    warmup_rounds=6, measured_rounds=60, window_rounds=10)
for d in range(1, 8):
    pb.add_flow(0, d, 16 * 1024 * 1024, core_count=1, qp_begin=32 + (d - 1), qp_count=1, plane=g.PLANE_FM)
results.append(run_case(cidx, pb, nodes2, extra_env={"TILEXR_UDMA_SHARED_QP_COUNT": "39", "TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT": "16"})); cidx += 1

pb = g.PlanBuilder(name="A_urma_39qp_joint_fm7_clos", stage="deep", pattern="urma_joint_fm7_clos",
    backend="URMA_PUT", rank_size=16, card_class_tag="A", intra_inter_ratio="1:0",
    use_shared_qp=1, qp_6p=16, qp_2p=23, max_send_cores=39,
    warmup_rounds=6, measured_rounds=60, window_rounds=10)
for d in range(1, 8):
    pb.add_flow(0, d, 16 * 1024 * 1024, core_count=1, qp_begin=32 + (d - 1), qp_count=1, plane=g.PLANE_FM)
pb.add_clos_split_flow(0, 8, 64 * 1024 * 1024, (3, 1), (0, 16), (16, 8), 16, 8)
results.append(run_case(cidx, pb, nodes2, extra_env={"TILEXR_UDMA_SHARED_QP_COUNT": "39", "TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT": "16"})); cidx += 1

# ================= PART B: MEM Ceiling, 1-to-N Fanout Mystery & Physical Ports =================
# B1. MEM 1-to-1 intra A (0 -> 8) + hccn u=1 physical ports! (64 MiB x 10000 rounds = ~3.2s)
pb = g.PlanBuilder(name="B_mem_1to1_A_c24_phys_u1", stage="deep", pattern="mem_1to1_phys_u1",
    backend="MEM_WRITE", rank_size=16, card_class_tag="A", intra_inter_ratio="1:0",
    use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=24,
    warmup_rounds=20, measured_rounds=10000, window_rounds=1000)
pb.add_flow(0, 8, 64 * 1024 * 1024, core_count=24)
results.append(run_case(cidx, pb, nodes2, hccn_u=1, hccn_dev=0)); cidx += 1

# B2. MEM bidir (0 <-> 8) & MEM_READ (0 <- 8)
pb = g.PlanBuilder(name="B_mem_bidir_A_c24", stage="deep", pattern="mem_bidir",
    backend="MEM_WRITE", rank_size=16, card_class_tag="A", intra_inter_ratio="1:0",
    use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=24,
    warmup_rounds=6, measured_rounds=60, window_rounds=10)
pb.add_flow(0, 8, 32 * 1024 * 1024, core_count=24)
pb.add_flow(8, 0, 32 * 1024 * 1024, core_count=24)
results.append(run_case(cidx, pb, nodes2)); cidx += 1

pb = g.PlanBuilder(name="B_mem_read_A_c24", stage="deep", pattern="mem_read",
    backend="MEM_READ", rank_size=16, card_class_tag="A", intra_inter_ratio="1:0",
    use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=24,
    warmup_rounds=6, measured_rounds=60, window_rounds=10)
pb.add_flow(0, 8, 32 * 1024 * 1024, core_count=24)
results.append(run_case(cidx, pb, nodes2)); cidx += 1

# B3. MEM FullMesh 7-port: c28 + hccn u=0 physical ports, and c42 (6 cores/port)
pb = g.PlanBuilder(name="B_mem_fm7_A_c28_phys_u0", stage="deep", pattern="mem_fm7_phys_u0",
    backend="MEM_WRITE", rank_size=16, card_class_tag="A", intra_inter_ratio="1:0",
    use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=28,
    warmup_rounds=20, measured_rounds=8000, window_rounds=1000)
for d in range(1, 8):
    pb.add_flow(0, d, 16 * 1024 * 1024, core_count=4, plane=g.PLANE_FM)
results.append(run_case(cidx, pb, nodes2, hccn_u=0, hccn_dev=0)); cidx += 1

pb = g.PlanBuilder(name="B_mem_fm7_A_c42", stage="deep", pattern="mem_fm7_c42",
    backend="MEM_WRITE", rank_size=16, card_class_tag="A", intra_inter_ratio="1:0",
    use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=42,
    warmup_rounds=6, measured_rounds=60, window_rounds=10)
for d in range(1, 8):
    pb.add_flow(0, d, 16 * 1024 * 1024, core_count=6, plane=g.PLANE_FM)
results.append(run_case(cidx, pb, nodes2)); cidx += 1

# B4. MEM 1-to-2 & 1-to-4 intra-cab (A and B) on nodes5 (40P) to crack the 200.7 GB/s mystery!
if len(nodes5) >= 5:
    pb = g.PlanBuilder(name="B_mem_1to2_A_c32", stage="deep", pattern="mem_1to2_A",
        backend="MEM_WRITE", rank_size=n5_ranks, card_class_tag="A", intra_inter_ratio="1:0",
        use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=32,
        warmup_rounds=6, measured_rounds=60, window_rounds=10)
    for d in (8, 16):
        pb.add_flow(0, d, 32 * 1024 * 1024, core_count=16)
    results.append(run_case(cidx, pb, nodes5)); cidx += 1

    pb = g.PlanBuilder(name="B_mem_1to4_A_c32_phys_u1", stage="deep", pattern="mem_1to4_A_phys_u1",
        backend="MEM_WRITE", rank_size=n5_ranks, card_class_tag="A", intra_inter_ratio="1:0",
        use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=32,
        warmup_rounds=20, measured_rounds=8000, window_rounds=1000)
    for d in (8, 16, 24, 32):
        pb.add_flow(0, d, 24 * 1024 * 1024, core_count=8)
    results.append(run_case(cidx, pb, nodes5, hccn_u=1, hccn_dev=0)); cidx += 1

    pb = g.PlanBuilder(name="B_mem_1to4_B_c32", stage="deep", pattern="mem_1to4_B",
        backend="MEM_WRITE", rank_size=n5_ranks, card_class_tag="B", intra_inter_ratio="1:0",
        use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=32,
        warmup_rounds=6, measured_rounds=60, window_rounds=10)
    for d in (12, 20, 28, 36):
        pb.add_flow(4, d, 24 * 1024 * 1024, core_count=8)
    results.append(run_case(cidx, pb, nodes5)); cidx += 1

    # URMA 1-to-4 intra-cab A (16+8 QP split 4x4 + 4x2 across 4 targets)
    pb = g.PlanBuilder(name="B_urma_1to4_A_16p8", stage="deep", pattern="urma_1to4_A",
        backend="URMA_PUT", rank_size=n5_ranks, card_class_tag="A", intra_inter_ratio="1:0",
        use_shared_qp=1, qp_6p=16, qp_2p=8, max_send_cores=24,
        warmup_rounds=6, measured_rounds=60, window_rounds=10)
    for i, d in enumerate((8, 16, 24, 32)):
        pb.add_clos_split_flow(0, d, 24 * 1024 * 1024, (3, 1), (i * 4, 4), (16 + i * 2, 2), 4, 2)
    results.append(run_case(cidx, pb, nodes5)); cidx += 1

    # ================= PART C: K=4 Incast (4A->1A, 4A->1B) & Single-Box Aggregate Egress (4A, 4B, 8all) =================
    for bk_tag, bk_name in (("mem", "MEM_WRITE"), ("urma", "URMA_PUT")):
        for tgt_tag, tgt in (("to1A", 0), ("to1B", 4)):
            pb = g.PlanBuilder(name=f"C_{bk_tag}_incast_4A_{tgt_tag}", stage="deep", pattern=f"incast_4A_{tgt_tag}",
                backend=bk_name, rank_size=n5_ranks, card_class_tag="A" if tgt == 0 else "B", intra_inter_ratio="1:0",
                use_shared_qp=1 if bk_tag == "urma" else 0, qp_6p=16 if bk_tag == "urma" else 0, qp_2p=8 if bk_tag == "urma" else 0,
                max_send_cores=24, warmup_rounds=6, measured_rounds=60, window_rounds=10)
            for src in (8, 16, 24, 32):
                if bk_tag == "urma":
                    pb.add_clos_split_flow(src, tgt, 32 * 1024 * 1024, (3, 1), (0, 16), (16, 8), 16, 8)
                else:
                    pb.add_flow(src, tgt, 32 * 1024 * 1024, core_count=24)
            results.append(run_case(cidx, pb, nodes5)); cidx += 1

# Single-box aggregate egress on 16P (w0 -> w1: 4A, 4B, 8all)
for bk_tag, bk_name in (("mem", "MEM_WRITE"), ("urma", "URMA_PUT")):
    for grp_tag, srcs in (("4A", [0, 1, 2, 3]), ("4B", [4, 5, 6, 7]), ("8all", list(range(8)))):
        pb = g.PlanBuilder(name=f"C_{bk_tag}_box_egress_{grp_tag}", stage="deep", pattern=f"box_egress_{grp_tag}",
            backend=bk_name, rank_size=16, card_class_tag=grp_tag, intra_inter_ratio="1:0",
            use_shared_qp=1 if bk_tag == "urma" else 0, qp_6p=16 if bk_tag == "urma" else 0, qp_2p=8 if bk_tag == "urma" else 0,
            max_send_cores=24, warmup_rounds=6, measured_rounds=60, window_rounds=10)
        for s in srcs:
            if bk_tag == "urma":
                pb.add_clos_split_flow(s, s + 8, 32 * 1024 * 1024, (3, 1), (0, 16), (16, 8), 16, 8)
            else:
                pb.add_flow(s, s + 8, 32 * 1024 * 1024, core_count=24)
        results.append(run_case(cidx, pb, nodes2)); cidx += 1

summary = {
    "idle_map": idle_map,
    "cab0_nodes_used": [w["idx"] for w in nodes5],
    "cab1_full_count": len(cab1_full),
    "cases": results,
}
with open(f"{RUN_DIR}/summary/deep_cab0_results.json", "w", encoding="utf-8") as fp:
    json.dump(summary, fp, indent=2, ensure_ascii=False)
print("DEEP_SUMMARY=" + json.dumps(summary, ensure_ascii=False))
'''

    rc, so, se = run(
        ssh_base(key_path) + [
            f"bash -c 'set -euo pipefail; cat > {TMP_ROOT}/run_cab0_deep_probe.py; chmod +x {TMP_ROOT}/run_cab0_deep_probe.py; echo RUNNER_OK'"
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
        f"python3 -u {TMP_ROOT}/run_cab0_deep_probe.py'"
    ]
    rc, so, se = run(exec_cmd, timeout=520)
    if rc != 0:
        sys.stderr.write(f"deep probe rc={rc}\nso={so[-1200:]}\nse={se[-1200:]}\n")
        sys.exit(rc)

    for ln in reversed(so.splitlines()):
        if ln.startswith(("DEEP_SUMMARY=", "DEEP_BUSY=")):
            print(ln[:60000])
            return
    sys.stderr.write("no summary line\n" + so[-1500:] + "\n")
    sys.exit(5)


if __name__ == "__main__":
    main()
