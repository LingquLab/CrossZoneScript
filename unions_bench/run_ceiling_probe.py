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
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=10",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-i", key_path, "-p", SSH_PORT, SSH_HOST,
    ]


def run(cmd, timeout=480, stdin_bytes=None):
    p = subprocess.run(cmd, input=stdin_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    return p.returncode, clean(p.stdout.decode("utf-8", "replace")), clean(p.stderr.decode("utf-8", "replace"))


def main():
    bench_src = pathlib.Path(__file__).resolve().parent / "src"
    key_path = find_key()

    # 1. Sync updated tools/unions_bench and ensure latest binary is built & installed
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
        f"mkdir -p {TMP_ROOT}/build_bench; "
        f"cmake -S {NFS_REPO}/tools/unions_bench -B {TMP_ROOT}/build_bench "
        f"-DCMAKE_INSTALL_PREFIX={NFS_INSTALL} -DTILEXR_INSTALL_PREFIX={NFS_INSTALL} "
        f"-DTILEXR_UNIONS_AICORE_ARCH=dav-c310-vec > {TMP_ROOT}/build_bench_ceil.log 2>&1; "
        f"cmake --build {TMP_ROOT}/build_bench -j 16 >> {TMP_ROOT}/build_bench_ceil.log 2>&1; "
        f"cmake --install {TMP_ROOT}/build_bench >> {TMP_ROOT}/build_bench_ceil.log 2>&1; "
        f"echo SYNC_BUILD_OK"
    )
    rc, so, se = run(
        ssh_base(key_path) + [f"bash -c '{build_sh}'"],
        timeout=120,
        stdin_bytes=buf.getvalue(),
    )
    if rc != 0 or "SYNC_BUILD_OK" not in so:
        sys.stderr.write(f"sync/build failed rc={rc} so={so[-600:]} se={se[-600:]}\n")
        sys.exit(2)

    remote_runner = r'''#!/usr/bin/env python3
import concurrent.futures, json, os, re, socket, subprocess, sys, time

NFS_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_unions_bench"
NFS_INSTALL = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr_unions_v1"
RUN_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261231_144401_ma-job-438bc214-cfc9-4924-9c12-4203719058b2"
TMP_ROOT = "/tmp/tilexr/admin/ma-job-438bc214-cfc9-4924-9c12-4203719058b2"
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
        out = p.stdout
        idle_devs = [int(m) for m in re.findall(r"No running processes found in NPU (\d+)", out)]
        busy_lines = []
        for ln in out.splitlines():
            if "|" in ln and any(k in ln for k in ("python", "tilexr", "bench", "torch", "mpirun")):
                busy_lines.append(ln.strip()[:90])
        return {"idx": idx, "ip": ip, "rc": p.returncode, "idle": sorted(set(idle_devs)), "busy_procs": busy_lines[:3]}
    except Exception as e:
        return {"idx": idx, "ip": ip, "rc": -1, "idle": [], "err": str(e)[:100]}

with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    cluster_scan = list(ex.map(probe_worker, range(len(ips))))

# Select idle nodes: prefer Cab0 (0..7) + Cab0 (0..7) + Cab1 (8..15) sharing a Class-A dev (0..3)
sel_mode = None
sel_dev = None
sel_nodes = None
for dev in (0, 1, 2, 3):
    cab0 = [w for w in cluster_scan[:8] if dev in w["idle"]]
    cab1 = [w for w in cluster_scan[8:] if dev in w["idle"]]
    if len(cab0) >= 2 and len(cab1) >= 1:
        sel_mode = "3P_CROSS_CAB"
        sel_dev = dev
        sel_nodes = [cab0[0], cab0[1], cab1[0]]
        break

if sel_mode is None:
    for dev in (0, 1, 2, 3):
        cab0 = [w for w in cluster_scan[:8] if dev in w["idle"]]
        if len(cab0) >= 2:
            sel_mode = "2P_INTRA_CAB"
            sel_dev = dev
            sel_nodes = [cab0[0], cab0[1]]
            break

if sel_mode is None:
    print("CEILING_BUSY=" + json.dumps({"busy": True, "cluster_scan": cluster_scan}, ensure_ascii=False))
    sys.exit(0)

# Refresh NFS on selected remote workers
w0_ip = ips[0]
sel_ips = [w["ip"] for w in sel_nodes]
for w in sel_nodes:
    if w["idx"] != 0:
        subprocess.run(
            ["ssh", "-n", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
             "-p", "2222", w["ip"], f"ls {NFS_INSTALL}/bin {NFS_INSTALL}/lib64 >/dev/null 2>&1 || true"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15
        )

# Discover UP external ports on sel_nodes[0] / sel_dev via hccn_tool
def run_on_node(node, cmd_str):
    if node["idx"] == 0:
        p = subprocess.run(["bash", "-c", cmd_str], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20)
    else:
        p = subprocess.run(
            ["ssh", "-n", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
             "-p", "2222", node["ip"], cmd_str],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20
        )
    return p.stdout + "\n" + p.stderr

up_ports = []
port_probe_sh = (
    f"PATH=$PATH:/usr/local/Ascend/driver/tools; "
    f"for u in 0 1; do for p in 0 1 2 3 4 5 6 7; do "
    f"st=$(hccn_tool -g -link -i {sel_dev} -u $u -p $p 2>&1 | tr '\\n' ' '); "
    f"echo \"PORT $u/$p $st\"; done; done"
)
p_out = run_on_node(sel_nodes[0], port_probe_sh)
for ln in p_out.splitlines():
    if ln.startswith("PORT ") and "UP" in ln.upper():
        up_ports.append(ln.split()[1])

# Query hardware AI core count / chip info on worker-0
hw_info = run_on_node(sel_nodes[0], f"PATH=$PATH:/usr/local/sbin:/usr/local/Ascend/driver/tools; npu-smi info -t common -i {sel_dev} 2>&1 | grep -iE 'core|name|chip|hbm' | head -n 10")

plan_dir = f"{RUN_DIR}/summary/ceiling_plans"
out_base = f"{RUN_DIR}/summary/ceiling"
os.makedirs(plan_dir, exist_ok=True)
os.makedirs(out_base, exist_ok=True)

n_ranks = len(sel_nodes)
has_inter = (n_ranks == 3)
cases = []
def add_case(pb, route_spec=None, verify=False):
    pb.write(plan_dir)
    cases.append((pb, route_spec, verify))

# --- A. URMA Ceiling Sweep ---
spec_3p1 = "port_count:6,port_count:6,port_count:6,port_count:2"
if has_inter:
    for tag, dsts, msg_mb in [
        ("urma_excl_3p1_intra_64m", [1], 64),
        ("urma_excl_3p1_inter_64m", [2], 64),
        ("urma_excl_3p1_1to1_64m",  [1, 2], 64),
    ]:
        p = g.PlanBuilder(name=tag, stage="ceiling", pattern=tag, backend="URMA_PUT", rank_size=3,
            card_class_tag="A", intra_inter_ratio="1:1" if len(dsts)==2 else ("1:0" if dsts==[1] else "0:1"),
            use_shared_qp=0, qp_6p=3, qp_2p=1, max_send_cores=8,
            warmup_rounds=6, measured_rounds=60, window_rounds=10)
        for d in dsts:
            p.add_clos_split_flow(0, d, msg_mb * 1024 * 1024, (3, 1), (0, 3), (3, 1), 3, 1)
        add_case(p, route_spec=spec_3p1, verify=(tag == "urma_excl_3p1_1to1_64m"))

    # Shared QP count sweep at 3P: 8+4, 12+4, 16+8, 16+16, 24+8
    for qp6, qp2 in ((8, 4), (12, 4), (16, 8), (16, 16), (24, 8)):
        p = g.PlanBuilder(name=f"urma_sqp_{qp6}p{qp2}_1to1_64m", stage="ceiling", pattern=f"urma_sqp_{qp6}p{qp2}_1to1",
            backend="URMA_PUT", rank_size=3, card_class_tag="A", intra_inter_ratio="1:1",
            use_shared_qp=1, qp_6p=qp6, qp_2p=qp2, max_send_cores=qp6 + qp2,
            warmup_rounds=6, measured_rounds=60, window_rounds=10)
        h6, h2 = qp6 // 2, qp2 // 2
        p.add_clos_split_flow(0, 1, 64 * 1024 * 1024, (3, 1), (0, h6), (qp6, h2), h6, h2)
        p.add_clos_split_flow(0, 2, 64 * 1024 * 1024, (3, 1), (h6, qp6 - h6), (qp6 + h2, qp2 - h2), qp6 - h6, qp2 - h2)
        add_case(p, verify=(qp6 == 16 and qp2 == 8))

    # URMA 16+8 pure intra / pure inter / bidir 1:1
    for tag, dst, msg_mb in [("urma_sqp_16p8_intra_64m", 1, 64), ("urma_sqp_16p8_inter_64m", 2, 64), ("urma_sqp_16p8_intra_128m", 1, 128)]:
        p = g.PlanBuilder(name=tag, stage="ceiling", pattern=tag, backend="URMA_PUT", rank_size=3,
            card_class_tag="A", intra_inter_ratio="1:0" if dst == 1 else "0:1",
            use_shared_qp=1, qp_6p=16, qp_2p=8, max_send_cores=24,
            warmup_rounds=4, measured_rounds=40, window_rounds=10)
        p.add_clos_split_flow(0, dst, msg_mb * 1024 * 1024, (3, 1), (0, 16), (16, 8), 16, 8)
        add_case(p)

    # URMA 16+8 full-duplex bidirectional 1:1 (rank0 <-> rank1 and rank0 <-> rank2)
    p = g.PlanBuilder(name="urma_sqp_16p8_bidir_1to1_64m", stage="ceiling", pattern="urma_sqp_16p8_bidir_1to1",
        backend="URMA_PUT", rank_size=3, card_class_tag="A", intra_inter_ratio="1:1",
        use_shared_qp=1, qp_6p=16, qp_2p=8, max_send_cores=24,
        warmup_rounds=6, measured_rounds=60, window_rounds=10)
    p.add_clos_split_flow(0, 1, 64 * 1024 * 1024, (3, 1), (0, 8), (16, 4), 8, 4)
    p.add_clos_split_flow(0, 2, 64 * 1024 * 1024, (3, 1), (8, 8), (20, 4), 8, 4)
    p.add_clos_split_flow(1, 0, 64 * 1024 * 1024, (3, 1), (0, 8), (16, 4), 8, 4)
    p.add_clos_split_flow(2, 0, 64 * 1024 * 1024, (3, 1), (0, 8), (16, 4), 8, 4)
    add_case(p)

    # --- B. MEM Ceiling Sweep (88 KiB x 2 Ping-Pong, zero inter-round MTE3_S; 16/24/32/40/48 AIV cores) ---
    for cores in (16, 24, 32, 40, 48):
        p = g.PlanBuilder(name=f"mem_1to1_A_c{cores}_32m", stage="ceiling", pattern=f"mem_1to1_A_c{cores}",
            backend="MEM_WRITE", rank_size=3, card_class_tag="A", intra_inter_ratio="1:1",
            use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=cores,
            warmup_rounds=6, measured_rounds=60, window_rounds=10)
        p.add_flow(0, 1, 32 * 1024 * 1024, core_count=cores // 2)
        p.add_flow(0, 2, 32 * 1024 * 1024, core_count=cores - cores // 2)
        add_case(p, verify=(cores == 32))

    for tag, dst, cores in [
        ("mem_intra_A_c32_32m", 1, 32),
        ("mem_intra_A_c40_32m", 1, 40),
        ("mem_intra_A_c48_32m", 1, 48),
        ("mem_inter_A_c32_32m", 2, 32),
        ("mem_inter_A_c40_32m", 2, 40),
        ("mem_inter_A_c48_32m", 2, 48),
    ]:
        p = g.PlanBuilder(name=tag, stage="ceiling", pattern=tag, backend="MEM_WRITE", rank_size=3,
            card_class_tag="A", intra_inter_ratio="1:0" if dst == 1 else "0:1",
            use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=cores,
            warmup_rounds=6, measured_rounds=60, window_rounds=10)
        p.add_flow(0, dst, 32 * 1024 * 1024, core_count=cores)
        add_case(p)
else:
    # 2P intra-cabinet fallback
    p = g.PlanBuilder(name="urma_excl_3p1_intra_64m", stage="ceiling", pattern="urma_excl_3p1_intra_64m",
        backend="URMA_PUT", rank_size=2, card_class_tag="A", intra_inter_ratio="1:0",
        use_shared_qp=0, qp_6p=3, qp_2p=1, max_send_cores=8,
        warmup_rounds=6, measured_rounds=60, window_rounds=10)
    p.add_clos_split_flow(0, 1, 64 * 1024 * 1024, (3, 1), (0, 3), (3, 1), 3, 1)
    add_case(p, route_spec=spec_3p1, verify=True)

    for qp6, qp2 in ((8, 4), (12, 4), (16, 8), (16, 16), (24, 8)):
        p = g.PlanBuilder(name=f"urma_sqp_{qp6}p{qp2}_intra_64m", stage="ceiling", pattern=f"urma_sqp_{qp6}p{qp2}_intra",
            backend="URMA_PUT", rank_size=2, card_class_tag="A", intra_inter_ratio="1:0",
            use_shared_qp=1, qp_6p=qp6, qp_2p=qp2, max_send_cores=qp6 + qp2,
            warmup_rounds=6, measured_rounds=60, window_rounds=10)
        p.add_clos_split_flow(0, 1, 64 * 1024 * 1024, (3, 1), (0, qp6), (qp6, qp2), qp6, qp2)
        add_case(p, verify=(qp6 == 16 and qp2 == 8))

    for cores in (16, 24, 32, 40, 48):
        p = g.PlanBuilder(name=f"mem_intra_A_c{cores}_32m", stage="ceiling", pattern=f"mem_intra_A_c{cores}",
            backend="MEM_WRITE", rank_size=2, card_class_tag="A", intra_inter_ratio="1:0",
            use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=cores,
            warmup_rounds=6, measured_rounds=60, window_rounds=10)
        p.add_flow(0, 1, 32 * 1024 * 1024, core_count=cores)
        add_case(p, verify=(cores == 32))

# Refresh NFS on selected remote workers so plans are visible
for w in sel_nodes:
    if w["idx"] != 0:
        subprocess.run(
            ["ssh", "-n", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
             "-p", "2222", w["ip"], f"ls {plan_dir} >/dev/null 2>&1 || true"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15
        )

host_spec = ",".join(f"{ip}:1" for ip in sel_ips)
comm_host = sel_ips[0]
ld_path = f"{NFS_INSTALL}/lib64:{NFS_INSTALL}/lib:/usr/local/Ascend/driver/lib64/driver:" + os.environ.get("LD_LIBRARY_PATH", "")

results = []
for idx, (pb, route_spec, do_verify) in enumerate(cases):
    port = 13600 + idx
    case_out = f"{out_base}/{pb.name}"
    os.makedirs(case_out, exist_ok=True)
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
    if route_spec:
        env["TILEXR_UDMA_QP_ROUTE_SPEC"] = route_spec
        x_vars += ["-x", "TILEXR_UDMA_QP_ROUTE_SPEC"]

    cmd = [
        "/usr/local/openmpi/bin/mpirun", "--allow-run-as-root",
        "--mca", "routed", "direct",
        "--mca", "plm_rsh_args", "-p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null",
        "--map-by", "ppr:1:node",
        "-H", host_spec, "-np", str(n_ranks),
        *x_vars,
        BIN, "--plan", f"{plan_dir}/{pb.name}.plan", "--output-dir", case_out, "--device", str(sel_dev),
    ]
    if do_verify:
        cmd.append("--verify")

    t0 = time.time()
    p = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90)
    dt = time.time() - t0
    so = p.stdout.decode("utf-8", "replace")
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
    per_span = {r["rank"]: round(r.get("span_goodput_GBps", r["e2e_goodput_GBps_median"]), 2) for r in recv_rows}
    verify_ok = all(r.get("data_verify_pass", False) for r in rows) if rows else False
    rec = {
        "name": pb.name,
        "rc": p.returncode,
        "sec": round(dt, 2),
        "verify": verify_ok,
        "span_sum_GBps": span_sum,
        "med_sum_GBps": med_sum,
        "per_recv_span": per_span,
    }
    if p.returncode != 0:
        rec["err"] = (p.stderr.decode("utf-8", "replace") + "\n" + so)[-350:]
    results.append(rec)
    print(f"PROGRESS {idx+1}/{len(cases)} {pb.name} rc={p.returncode} span={span_sum} GB/s", flush=True)

# Dedicated long-window physical-port hccn_tool verification on sel_nodes[0] / sel_dev (<=8 ports per round)
hccn_verify = {}
if up_ports:
    phys_specs = [
        ("urma_16p8_phys", "URMA_PUT", 1, 16, 8, 24),
        ("mem_c40_phys",   "MEM_WRITE", 0, 0, 0, 40),
    ]
    for label, bk, shared, q6, q2, cores in phys_specs:
        pb = g.PlanBuilder(name=label, stage="ceiling", pattern=label, backend=bk, rank_size=n_ranks,
            card_class_tag="A", intra_inter_ratio="1:1" if has_inter else "1:0",
            use_shared_qp=shared, qp_6p=q6, qp_2p=q2, max_send_cores=cores,
            warmup_rounds=10, measured_rounds=400 if bk == "URMA_PUT" else 200, window_rounds=20)
        if bk == "URMA_PUT":
            if has_inter:
                pb.add_clos_split_flow(0, 1, 64 * 1024 * 1024, (3, 1), (0, 8), (16, 4), 8, 4)
                pb.add_clos_split_flow(0, 2, 64 * 1024 * 1024, (3, 1), (8, 8), (20, 4), 8, 4)
            else:
                pb.add_clos_split_flow(0, 1, 64 * 1024 * 1024, (3, 1), (0, 16), (16, 8), 16, 8)
        else:
            if has_inter:
                pb.add_flow(0, 1, 32 * 1024 * 1024, core_count=20)
                pb.add_flow(0, 2, 32 * 1024 * 1024, core_count=20)
            else:
                pb.add_flow(0, 1, 32 * 1024 * 1024, core_count=40)
        pb.write(plan_dir)
        for w in sel_nodes:
            if w["idx"] != 0:
                subprocess.run(["ssh", "-n", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                                "-p", "2222", w["ip"], f"ls {plan_dir} >/dev/null 2>&1 || true"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        port = 13700 + len(hccn_verify)
        env = os.environ.copy()
        env["LD_LIBRARY_PATH"] = ld_path
        env["ASCEND_HOME_PATH"] = "/usr/local/Ascend/cann-9.2.2"
        env["TILEXR_COMM_ID"] = f"{comm_host}:{port}"
        env["TILEXR_ENABLE_UDMA"] = "1" if bk == "URMA_PUT" else "0"
        x_vars = ["-x", "LD_LIBRARY_PATH", "-x", "ASCEND_HOME_PATH", "-x", "TILEXR_COMM_ID", "-x", "TILEXR_ENABLE_UDMA"]
        if bk == "URMA_PUT":
            env["TILEXR_UDMA_SHARED_QP_COUNT"] = "24"
            env["TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"] = "16"
            x_vars += ["-x", "TILEXR_UDMA_SHARED_QP_COUNT", "-x", "TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"]
        cmd = [
            "/usr/local/openmpi/bin/mpirun", "--allow-run-as-root",
            "--mca", "routed", "direct",
            "--mca", "plm_rsh_args", "-p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null",
            "--map-by", "ppr:1:node", "-H", host_spec, "-np", str(n_ranks), *x_vars,
            BIN, "--plan", f"{plan_dir}/{label}.plan", "--output-dir", f"{out_base}/{label}", "--device", str(sel_dev),
        ]
        os.makedirs(f"{out_base}/{label}", exist_ok=True)
        proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        time.sleep(2.5)
        port_readings = {}
        # Run hccn_tool on sel_nodes[0] (in chunks of <=8 ports: u=0 then u=1)
        for u_grp in ([p for p in up_ports if p.startswith("0/")], [p for p in up_ports if p.startswith("1/")]):
            if not u_grp or proc.poll() is not None:
                continue
            parts = []
            for up in u_grp:
                u, pid = up.split("/")
                parts.append(f"(out=$(hccn_tool -g -bandwidth -i {sel_dev} -u {u} -p {pid} -time 1500 2>&1 | tr '\\n' ' '); echo \"BW {up} $out\") &")
            sample_sh = "PATH=$PATH:/usr/local/Ascend/driver/tools; " + " ".join(parts) + " wait"
            s_out = run_on_node(sel_nodes[0], sample_sh)
            for ln in s_out.splitlines():
                if ln.startswith("BW "):
                    toks = ln.split(None, 2)
                    if len(toks) >= 3:
                        up, body = toks[1], toks[2]
                        tx_m = re.search(r"TX[^0-9]*([0-9]+\.[0-9]+|[0-9]+)", body)
                        rx_m = re.search(r"RX[^0-9]*([0-9]+\.[0-9]+|[0-9]+)", body)
                        if tx_m or rx_m:
                            port_readings[up] = {"tx": tx_m.group(1) if tx_m else None, "rx": rx_m.group(1) if rx_m else None}
                        else:
                            port_readings[up] = body[:90]
        so_b, se_b = proc.communicate(timeout=120)
        so = so_b.decode("utf-8", "replace")
        rows = [json.loads(ln[len("TILEXR_UNIONS_BENCH "):]) for ln in so.splitlines() if ln.startswith("TILEXR_UNIONS_BENCH ")]
        recv_rows = [r for r in rows if r.get("recv_bytes_per_round", 0) > 0]
        hccn_verify[label] = {
            "rc": proc.returncode,
            "span_sum_GBps": round(sum(r.get("span_goodput_GBps", r["e2e_goodput_GBps_median"]) for r in recv_rows), 2),
            "per_recv": {r["rank"]: round(r.get("span_goodput_GBps", r["e2e_goodput_GBps_median"]), 2) for r in recv_rows},
            "ports_bw": port_readings,
        }

summary = {
    "mode": sel_mode,
    "dev": sel_dev,
    "nodes": [{"idx": w["idx"], "ip": w["ip"]} for w in sel_nodes],
    "cluster_idle_summary": {f"w{w['idx']}": len(w["idle"]) for w in cluster_scan},
    "hw_info": hw_info.strip()[:300],
    "up_ports": up_ports,
    "cases": results,
    "hccn_verify": hccn_verify,
}
with open(f"{RUN_DIR}/summary/ceiling_results.json", "w", encoding="utf-8") as fp:
    json.dump(summary, fp, indent=2, ensure_ascii=False)
print("CEILING_SUMMARY=" + json.dumps(summary, ensure_ascii=False))
'''

    rc, so, se = run(
        ssh_base(key_path) + [
            f"bash -c 'set -euo pipefail; cat > {TMP_ROOT}/run_ceiling_probe.py; chmod +x {TMP_ROOT}/run_ceiling_probe.py; echo RUNNER_OK'"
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
        f"python3 -u {TMP_ROOT}/run_ceiling_probe.py'"
    ]
    rc, so, se = run(exec_cmd, timeout=480)
    if rc != 0:
        sys.stderr.write(f"ceiling rc={rc}\nso={so[-1200:]}\nse={se[-1200:]}\n")
        sys.exit(rc)

    for ln in reversed(so.splitlines()):
        if ln.startswith(("CEILING_SUMMARY=", "CEILING_BUSY=")):
            print(ln[:60000])
            return
    sys.stderr.write("no summary line\n" + so[-1500:] + "\n")
    sys.exit(5)


if __name__ == "__main__":
    main()
