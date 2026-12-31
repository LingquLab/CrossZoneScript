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

    # 1. Sync updated tools/unions_bench
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for root, _, files in os.walk(bench_src):
            rel = pathlib.Path(root).relative_to(bench_src)
            for fn in files:
                full = pathlib.Path(root) / fn
                tf.add(full, arcname=(rel / fn).as_posix())
    rc, so, se = run(
        ssh_base(key_path) + [
            f"bash -c 'set -euo pipefail; tar -xzf - -C {NFS_REPO}/tools/unions_bench; echo SYNC_OK'"
        ],
        timeout=60,
        stdin_bytes=buf.getvalue(),
    )
    if rc != 0 or "SYNC_OK" not in so:
        sys.stderr.write(f"sync failed rc={rc} se={se[-400:]}\n")
        sys.exit(2)

    remote_runner = r'''#!/usr/bin/env python3
import json, os, re, socket, subprocess, sys, time

NFS_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_unions_bench"
NFS_INSTALL = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr_unions_v1"
RUN_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261231_144401_ma-job-438bc214-cfc9-4924-9c12-4203719058b2"
TMP_ROOT = "/tmp/tilexr/admin/ma-job-438bc214-cfc9-4924-9c12-4203719058b2"
BIN = f"{NFS_INSTALL}/bin/tilexr_unions_bench"

sys.path.insert(0, f"{NFS_REPO}/tools/unions_bench/scripts")
import gen_traffic_plans as g

hosts = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
w0, w1, w8 = [socket.gethostbyname(hosts[i]) for i in (0, 1, 8)]

# 1. Check whether NPU 0 on w0, w1, w8 is idle (wait up to 45s if another short job is finishing)
def is_dev0_idle(ip):
    cmd = ["npu-smi", "info", "-t", "usages", "-i", "0"] if ip == w0 else [
        "ssh", "-n", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-p", "2222", ip,
        "npu-smi info 2>/dev/null | grep -E 'No running processes found in NPU 0' | wc -l"
    ]
    if ip == w0:
        p = subprocess.run(["bash", "-c", "npu-smi info 2>/dev/null | grep -E 'No running processes found in NPU 0' | wc -l"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    else:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return p.stdout.strip() == "1"

idle_ok = False
for attempt in range(10):
    if all(is_dev0_idle(ip) for ip in (w0, w1, w8)):
        idle_ok = True
        break
    time.sleep(5)

if not idle_ok:
    p_ps = subprocess.run(["bash", "-c", "ps -ef | grep -E 'tilexr|mpirun|inter_benchmark' | grep -v grep | head -n 6"],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    print("CEILING_BUSY=" + json.dumps({"busy": True, "procs": p_ps.stdout.strip().splitlines()}, ensure_ascii=False))
    sys.exit(0)

# Refresh NFS on w1, w8
for h in (w1, w8):
    subprocess.run(
        ["ssh", "-n", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-p", "2222", h,
         f"ls {NFS_INSTALL}/bin {NFS_INSTALL}/lib64 >/dev/null 2>&1 || true"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15
    )

# 2. Discover UP external ports on NPU 0 via hccn_tool
up_ports = []
for u in (0, 1):
    for p_id in range(8):
        p = subprocess.run(["hccn_tool", "-g", "-link", "-i", "0", "-u", str(u), "-p", str(p_id)],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        txt = (p.stdout + p.stderr).strip()
        if "UP" in txt.upper():
            up_ports.append(f"{u}/{p_id}")

plan_dir = f"{RUN_DIR}/summary/ceiling_plans"
out_base = f"{RUN_DIR}/summary/ceiling"
os.makedirs(plan_dir, exist_ok=True)
os.makedirs(out_base, exist_ok=True)

# 3P topology: rank 0 = w0/NPU0 (Cab0 Box0), rank 1 = w1/NPU0 (Cab0 Box1), rank 2 = w8/NPU0 (Cab1 Box0)
cases = []
def add_case(pb, route_spec=None, verify=False, sample_hccn=False):
    pb.write(plan_dir)
    cases.append((pb, route_spec, verify, sample_hccn))

# --- A. URMA Ceiling Sweep (3P: exclusive QP vs Shared QP 8+4 / 12+4 / 16+8 / 16+16 / 24+8, 64 MiB steady) ---
# A1. Exclusive QP (port_count:6,6,6,2 -> 4 QP total)
spec_3p1 = "port_count:6,port_count:6,port_count:6,port_count:2"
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
    add_case(p, route_spec=spec_3p1, verify=(tag == "urma_excl_3p1_1to1_64m"), sample_hccn=(tag == "urma_excl_3p1_1to1_64m"))

# A2. Shared QP count sweep at 3P (8+4, 12+4, 16+8, 16+16, 24+8) with 64 MiB 1:1 + pure intra/inter
for qp6, qp2 in ((8, 4), (12, 4), (16, 8), (16, 16), (24, 8)):
    p = g.PlanBuilder(name=f"urma_sqp_{qp6}p{qp2}_1to1_64m", stage="ceiling", pattern=f"urma_sqp_{qp6}p{qp2}_1to1",
        backend="URMA_PUT", rank_size=3, card_class_tag="A", intra_inter_ratio="1:1",
        use_shared_qp=1, qp_6p=qp6, qp_2p=qp2, max_send_cores=qp6 + qp2,
        warmup_rounds=6, measured_rounds=60, window_rounds=10)
    h6, h2 = qp6 // 2, qp2 // 2
    p.add_clos_split_flow(0, 1, 64 * 1024 * 1024, (3, 1), (0, h6), (qp6, h2), h6, h2)
    p.add_clos_split_flow(0, 2, 64 * 1024 * 1024, (3, 1), (h6, qp6 - h6), (qp6 + h2, qp2 - h2), qp6 - h6, qp2 - h2)
    add_case(p, verify=(qp6 == 16 and qp2 == 8), sample_hccn=(qp6 == 16 and qp2 == 8))

# A3. URMA 16+8 pure intra & pure inter 64 MiB + 128 MiB
for tag, dst, msg_mb in [("urma_sqp_16p8_intra_64m", 1, 64), ("urma_sqp_16p8_inter_64m", 2, 64), ("urma_sqp_16p8_intra_128m", 1, 128)]:
    p = g.PlanBuilder(name=tag, stage="ceiling", pattern=tag, backend="URMA_PUT", rank_size=3,
        card_class_tag="A", intra_inter_ratio="1:0" if dst == 1 else "0:1",
        use_shared_qp=1, qp_6p=16, qp_2p=8, max_send_cores=24,
        warmup_rounds=4, measured_rounds=40, window_rounds=10)
    p.add_clos_split_flow(0, dst, msg_mb * 1024 * 1024, (3, 1), (0, 16), (16, 8), 16, 8)
    add_case(p)

# --- B. MEM Ceiling Sweep (88 KiB x 2 Ping-Pong, zero inter-round MTE3_S; sweep 16 / 24 / 32 / 40 / 48 AIV cores!) ---
for cores in (16, 24, 32, 40, 48):
    p = g.PlanBuilder(name=f"mem_1to1_A_c{cores}_32m", stage="ceiling", pattern=f"mem_1to1_A_c{cores}",
        backend="MEM_WRITE", rank_size=3, card_class_tag="A", intra_inter_ratio="1:1",
        use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=cores,
        warmup_rounds=6, measured_rounds=60, window_rounds=10)
    p.add_flow(0, 1, 32 * 1024 * 1024, core_count=cores // 2)
    p.add_flow(0, 2, 32 * 1024 * 1024, core_count=cores - cores // 2)
    add_case(p, verify=(cores == 32), sample_hccn=(cores == 40))

for tag, dst, cores in [
    ("mem_intra_A_c32_32m", 1, 32),
    ("mem_intra_A_c40_32m", 1, 40),
    ("mem_inter_A_c32_32m", 2, 32),
    ("mem_inter_A_c40_32m", 2, 40),
]:
    p = g.PlanBuilder(name=tag, stage="ceiling", pattern=tag, backend="MEM_WRITE", rank_size=3,
        card_class_tag="A", intra_inter_ratio="1:0" if dst == 1 else "0:1",
        use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=cores,
        warmup_rounds=6, measured_rounds=60, window_rounds=10)
    p.add_flow(0, dst, 32 * 1024 * 1024, core_count=cores)
    add_case(p)

# Refresh NFS on w1, w8 so plans are visible
for h in (w1, w8):
    subprocess.run(
        ["ssh", "-n", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-p", "2222", h,
         f"ls {plan_dir} >/dev/null 2>&1 || true"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15
    )

host_spec_3p = f"{w0}:1,{w1}:1,{w8}:1"
ld_path = f"{NFS_INSTALL}/lib64:{NFS_INSTALL}/lib:/usr/local/Ascend/driver/lib64/driver:" + os.environ.get("LD_LIBRARY_PATH", "")

results = []
for idx, (pb, route_spec, do_verify, sample_hccn) in enumerate(cases):
    port = 13400 + idx
    case_out = f"{out_base}/{pb.name}"
    os.makedirs(case_out, exist_ok=True)
    env = os.environ.copy()
    env["LD_LIBRARY_PATH"] = ld_path
    env["ASCEND_HOME_PATH"] = "/usr/local/Ascend/cann-9.2.2"
    env["TILEXR_COMM_ID"] = f"{w0}:{port}"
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
        "-H", host_spec_3p, "-np", "3",
        *x_vars,
        BIN, "--plan", f"{plan_dir}/{pb.name}.plan", "--output-dir", case_out, "--device", "0",
    ]
    if do_verify:
        cmd.append("--verify")

    # Optional concurrent single-NPU hccn_tool bandwidth sampling (sample <=8 external ports on NPU 0 only!)
    hccn_proc = None
    hccn_log = f"{case_out}/hccn_dev0.log"
    if sample_hccn and up_ports:
        # Use up to 8 ports on NPU 0 (avoid 16-port contention!)
        ext_ports = up_ports[:8]
        # Start mpirun first, wait 1.5s for init, then sample 1500ms if still running
        pass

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

# 3. Dedicated long-window (5s) physical-port hccn_tool verification for URMA 16+8 1:1 and MEM c40 1:1
hccn_verify = {}
if up_ports:
    for label, bk, shared, q6, q2, cores in [
        ("urma_16p8_1to1_phys", "URMA_PUT", 1, 16, 8, 24),
        ("mem_c40_1to1_phys",   "MEM_WRITE", 0, 0, 0, 40),
    ]:
        pb = g.PlanBuilder(name=label, stage="ceiling", pattern=label, backend=bk, rank_size=3,
            card_class_tag="A", intra_inter_ratio="1:1",
            use_shared_qp=shared, qp_6p=q6, qp_2p=q2, max_send_cores=cores,
            warmup_rounds=10, measured_rounds=400 if bk == "URMA_PUT" else 200, window_rounds=20)
        if bk == "URMA_PUT":
            pb.add_clos_split_flow(0, 1, 64 * 1024 * 1024, (3, 1), (0, 8), (16, 4), 8, 4)
            pb.add_clos_split_flow(0, 2, 64 * 1024 * 1024, (3, 1), (8, 8), (20, 4), 8, 4)
        else:
            pb.add_flow(0, 1, 32 * 1024 * 1024, core_count=20)
            pb.add_flow(0, 2, 32 * 1024 * 1024, core_count=20)
        pb.write(plan_dir)
        for h in (w1, w8):
            subprocess.run(["ssh", "-n", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-p", "2222", h, f"ls {plan_dir} >/dev/null 2>&1 || true"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        port = 13500 + len(hccn_verify)
        env = os.environ.copy()
        env["LD_LIBRARY_PATH"] = ld_path
        env["ASCEND_HOME_PATH"] = "/usr/local/Ascend/cann-9.2.2"
        env["TILEXR_COMM_ID"] = f"{w0}:{port}"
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
            "--map-by", "ppr:1:node", "-H", host_spec_3p, "-np", "3", *x_vars,
            BIN, "--plan", f"{plan_dir}/{label}.plan", "--output-dir", f"{out_base}/{label}", "--device", "0",
        ]
        os.makedirs(f"{out_base}/{label}", exist_ok=True)
        # Sample all UP ports in chunks of <=8 ports (e.g. u=0 ports then u=1 ports if >8)
        proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        time.sleep(2.0)
        port_readings = {}
        # Split up_ports by u=0 vs u=1 (each <=8 ports)
        for u_grp in ([p for p in up_ports if p.startswith("0/")], [p for p in up_ports if p.startswith("1/")]):
            if not u_grp or proc.poll() is not None:
                continue
            procs = []
            for up in u_grp:
                u, pid = up.split("/")
                procs.append((up, subprocess.Popen(
                    ["hccn_tool", "-g", "-bandwidth", "-i", "0", "-u", u, "-p", pid, "-time", "1500"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
                )))
            for up, hp in procs:
                o, _ = hp.communicate(timeout=15)
                tx_m = re.search(r"TX[^0-9]*([0-9]+\.[0-9]+|[0-9]+)", o)
                rx_m = re.search(r"RX[^0-9]*([0-9]+\.[0-9]+|[0-9]+)", o)
                if tx_m or rx_m:
                    port_readings[up] = {"tx": tx_m.group(1) if tx_m else None, "rx": rx_m.group(1) if rx_m else None}
                else:
                    port_readings[up] = o.strip()[:80]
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

summary = {"up_ports_dev0": up_ports, "cases": results, "hccn_verify": hccn_verify}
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
        f"cmake --build {TMP_ROOT}/build_bench -j32 > {TMP_ROOT}/rebuild_ceil.log 2>&1; "
        f"cmake --install {TMP_ROOT}/build_bench >> {TMP_ROOT}/rebuild_ceil.log 2>&1; "
        f"python3 -u {TMP_ROOT}/run_ceiling_probe.py'"
    ]
    rc, so, se = run(exec_cmd, timeout=450)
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
