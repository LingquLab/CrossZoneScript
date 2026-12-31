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


def run(cmd, timeout=580, stdin_bytes=None):
    p = subprocess.run(cmd, input=stdin_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    return p.returncode, clean(p.stdout.decode("utf-8", "replace")), clean(p.stderr.decode("utf-8", "replace"))


def main():
    key_path = find_key()

    remote_runner = r'''#!/usr/bin/env python3
import concurrent.futures, json, os, re, socket, subprocess, sys, time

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

if len(cab0_full) < 4 or len(cab1_full) < 4:
    print("WAVE3_BUSY=" + json.dumps({"idle_map": idle_map}, ensure_ascii=False))
    sys.exit(0)

plan_dir = f"{RUN_DIR}/summary/wave3_plans"
out_base = f"{RUN_DIR}/summary/wave3"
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

def run_case(idx, pb, use_nodes, extra_env=None, clock_sync=False, timeout_s=110):
    pb.write(plan_dir)
    refresh_nfs(use_nodes)
    case_out = f"{out_base}/{pb.name}"
    os.makedirs(case_out, exist_ok=True)
    host_spec = ",".join(f"{w['ip']}:8" for w in use_nodes)
    np = len(use_nodes) * 8
    comm_host = use_nodes[0]["ip"]
    port = 16100 + idx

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
    if clock_sync:
        cmd.append("--clock-sync")

    t0 = time.time()
    p = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout_s)
    dt = time.time() - t0
    so = p.stdout.decode("utf-8", "replace")
    se = p.stderr.decode("utf-8", "replace")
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
    p50s = [r["p50_us"] for r in recv_rows]
    p99s = [r["p99_us"] for r in recv_rows]
    a_spans = [r.get("span_goodput_GBps", r["e2e_goodput_GBps_median"]) for r in recv_rows if (r["rank"] % 8) < 4]
    b_spans = [r.get("span_goodput_GBps", r["e2e_goodput_GBps_median"]) for r in recv_rows if (r["rank"] % 8) >= 4]
    rec = {
        "name": pb.name,
        "np": np,
        "rc": p.returncode,
        "sec": round(dt, 2),
        "n_recv": len(recv_rows),
        "sum_GBps": round(sum(spans), 2),
        "avg_GBps": round(sum(spans) / len(spans), 2) if spans else 0.0,
        "med_avg_GBps": round(sum(meds) / len(meds), 2) if meds else 0.0,
        "min_GBps": round(min(spans), 2) if spans else 0.0,
        "max_GBps": round(max(spans), 2) if spans else 0.0,
        "avgA_GBps": round(sum(a_spans) / len(a_spans), 2) if a_spans else 0.0,
        "avgB_GBps": round(sum(b_spans) / len(b_spans), 2) if b_spans else 0.0,
        "p50_med_us": round(sorted(p50s)[len(p50s)//2], 1) if p50s else 0.0,
        "p99_max_us": round(max(p99s), 1) if p99s else 0.0,
    }
    if clock_sync and rows:
        rec["clk_err_ns"] = max(r.get("clock_err_bound_ns", 0) for r in rows)
    if len(recv_rows) <= 10:
        rec["per_recv"] = {r["rank"]: round(r.get("span_goodput_GBps", r["e2e_goodput_GBps_median"]), 2) for r in recv_rows}
    if p.returncode != 0:
        rec["err"] = (se + "\n" + so)[-380:]
    print(f"PROGRESS {idx+1} {pb.name} np={np} rc={p.returncode} avg={rec['avg_GBps']} min={rec['min_GBps']} sum={rec['sum_GBps']}", flush=True)
    return rec

def build_a2a(name, bk, rank_size, msg_per_peer, mode="all", half_split=None,
              pacing="CONTINUOUS", warmup=10, measured=100, window=10, period_ns=3000000, guard_ns=50000, ratio="1:1"):
    is_u = bk.startswith("URMA")
    pb = g.PlanBuilder(name=name, stage="wave3", pattern=name, backend=bk, rank_size=rank_size,
        pacing=pacing, card_class_tag=mode, intra_inter_ratio=ratio,
        use_shared_qp=1 if is_u else 0, qp_6p=16 if is_u else 0, qp_2p=8 if is_u else 0,
        max_send_cores=24, warmup_rounds=warmup, measured_rounds=measured, window_rounds=window,
        period_ns=period_ns, guard_ns=guard_ns)
    for src in range(rank_size):
        if mode == "bipartite":
            assert half_split is not None
            dsts = list(range(half_split, rank_size)) if src < half_split else list(range(0, half_split))
        elif mode == "group":
            dsts = [d for d in range(rank_size) if (d // 8 != src // 8) and (d % 8 == src % 8)]
        else:
            dsts = [d for d in range(rank_size) if d // 8 != src // 8]
        if is_u:
            for idx_d, dst in enumerate(dsts):
                pb.add_clos_split_flow(src, dst, msg_per_peer, (3, 1), (idx_d % 16, 1), (16 + idx_d % 8, 1), 1, 1)
        else:
            cores_per = max(1, min(4, 24 // max(1, len(dsts))))
            for dst in dsts:
                pb.add_flow(src, dst, msg_per_peer, core_count=cores_per)
    return pb

results = []
cidx = 0

# ================= GROUP 1: The Ultimate 64P Showdown (Cab1-64P vs Split-64P vs Bipartite-64P) =================
split64 = cab0_full[:4] + cab1_full[:4]
# 1A. Full Single-Cabinet 64P (on Cab1 w8..w15 if all 8 idle)
if len(cab1_full) == 8:
    for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
        pb = build_a2a(f"G1_{bk_tag}_singlecab_64p_all", bk_name, 64, 1536 * 1024, mode="all", ratio="1:0", measured=100, window=10)
        results.append(run_case(cidx, pb, cab1_full)); cidx += 1
        pb = build_a2a(f"G1_{bk_tag}_singlecab_64p_group", bk_name, 64, 8192 * 1024, mode="group", ratio="1:0", measured=120, window=12)
        results.append(run_case(cidx, pb, cab1_full)); cidx += 1

# 1B. Full-Speed Split 64P (32 Cab0 + 32 Cab1, 1:1) - long steady span + group
for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
    pb = build_a2a(f"G1_{bk_tag}_split_64p_all", bk_name, 64, 1536 * 1024, mode="all", ratio="1:1", measured=100, window=10)
    results.append(run_case(cidx, pb, split64)); cidx += 1
    pb = build_a2a(f"G1_{bk_tag}_split_64p_group", bk_name, 64, 8192 * 1024, mode="group", ratio="1:1", measured=120, window=12)
    results.append(run_case(cidx, pb, split64)); cidx += 1

# 1C. Pure Inter-Cabinet Bipartite 64P (32 Cab0 <-> 32 Cab1, 100% inter-cab!)
for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
    pb = build_a2a(f"G1_{bk_tag}_bipartite_64p_inter", bk_name, 64, 2048 * 1024, mode="bipartite", half_split=32, ratio="0:1", measured=100, window=10)
    results.append(run_case(cidx, pb, split64)); cidx += 1

# ================= GROUP 2: Max-Scale Pod All2All (128P if all 16 idle, else symmetric 112P = 56+56) =================
k_sym = min(len(cab0_full), len(cab1_full))
pod_nodes = cab0_full[:k_sym] + cab1_full[:k_sym]
pod_np = len(pod_nodes) * 8
for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
    pb = build_a2a(f"G2_{bk_tag}_pod_{pod_np}p_all", bk_name, pod_np, 512 * 1024, mode="all", ratio="1:1", measured=120, window=12)
    results.append(run_case(cidx, pb, pod_nodes, timeout_s=130)); cidx += 1
    pb = build_a2a(f"G2_{bk_tag}_pod_{pod_np}p_bipartite_inter", bk_name, pod_np, 1024 * 1024, mode="bipartite", half_split=pod_np // 2, ratio="0:1", measured=100, window=10)
    results.append(run_case(cidx, pb, pod_nodes, timeout_s=130)); cidx += 1

# ================= GROUP 3: Cross-Cab Single-Card Ceilings & 3-Way Joint Egress (24P: w0, w1, w8) =================
nodes3 = [cab0_full[0], cab0_full[1], cab1_full[0]]
# 3A. MEM 1:1 (0 -> intra 8 + inter 16) core scaling c24 / c32 / c40 / c48 + pure inter c32 / c40
for cores in (24, 32, 40, 48):
    pb = g.PlanBuilder(name=f"G3_mem_cross_1to1_A_c{cores}", stage="wave3", pattern="mem_cross_1to1",
        backend="MEM_WRITE", rank_size=24, card_class_tag="A", intra_inter_ratio="1:1",
        use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=cores,
        warmup_rounds=10, measured_rounds=100, window_rounds=10)
    pb.add_flow(0, 8,  32 * 1024 * 1024, core_count=cores // 2)
    pb.add_flow(0, 16, 32 * 1024 * 1024, core_count=cores - cores // 2)
    results.append(run_case(cidx, pb, nodes3)); cidx += 1

for cores in (32, 40):
    pb = g.PlanBuilder(name=f"G3_mem_inter_only_A_c{cores}", stage="wave3", pattern="mem_inter_only",
        backend="MEM_WRITE", rank_size=24, card_class_tag="A", intra_inter_ratio="0:1",
        use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=cores,
        warmup_rounds=10, measured_rounds=100, window_rounds=10)
    pb.add_flow(0, 16, 32 * 1024 * 1024, core_count=cores)
    results.append(run_case(cidx, pb, nodes3)); cidx += 1

# 3B. URMA 39-QP 3-Way Joint Egress (FM7 + intra-Clos + inter-Clos) + MEM 3-Way Joint c44!
pb = g.PlanBuilder(name="G3_urma_39qp_3way_joint", stage="wave3", pattern="urma_3way_joint",
    backend="URMA_PUT", rank_size=24, card_class_tag="A", intra_inter_ratio="1:1",
    use_shared_qp=1, qp_6p=16, qp_2p=23, max_send_cores=39,
    warmup_rounds=10, measured_rounds=100, window_rounds=10)
for d in range(1, 8):
    pb.add_flow(0, d, 8 * 1024 * 1024, core_count=1, qp_begin=32 + (d - 1), qp_count=1, plane=g.PLANE_FM)
pb.add_clos_split_flow(0, 8,  32 * 1024 * 1024, (3, 1), (0, 8), (16, 4), 8, 4)
pb.add_clos_split_flow(0, 16, 32 * 1024 * 1024, (3, 1), (8, 8), (20, 4), 8, 4)
results.append(run_case(cidx, pb, nodes3, extra_env={"TILEXR_UDMA_SHARED_QP_COUNT": "39", "TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT": "16"})); cidx += 1

pb = g.PlanBuilder(name="G3_mem_3way_joint_A_c45", stage="wave3", pattern="mem_3way_joint",
    backend="MEM_WRITE", rank_size=24, card_class_tag="A", intra_inter_ratio="1:1",
    use_shared_qp=0, qp_6p=0, qp_2p=0, max_send_cores=45,
    warmup_rounds=10, measured_rounds=100, window_rounds=10)
for d in range(1, 8):
    pb.add_flow(0, d, 8 * 1024 * 1024, core_count=3, plane=g.PLANE_FM)
pb.add_flow(0, 8,  32 * 1024 * 1024, core_count=12)
pb.add_flow(0, 16, 32 * 1024 * 1024, core_count=12)
results.append(run_case(cidx, pb, nodes3)); cidx += 1

# ================= GROUP 4: Clean Large-Span S* & ALIGNED_BURST at Split 64P =================
for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
    for sz_kb, m_rds, w_rds in [(64, 1000, 100), (256, 400, 40), (1024, 120, 12)]:
        pb = build_a2a(f"G4_{bk_tag}_split64p_S{sz_kb}K_cont", bk_name, 64, sz_kb * 1024, mode="all",
            ratio="1:1", warmup=20, measured=m_rds, window=w_rds)
        results.append(run_case(cidx, pb, split64)); cidx += 1
    for sz_kb, p_ns in [(64, 2000000), (1024, 5000000)]:
        pb = build_a2a(f"G4_{bk_tag}_split64p_S{sz_kb}K_burst", bk_name, 64, sz_kb * 1024, mode="all",
            ratio="1:1", pacing="ALIGNED_BURST", warmup=4, measured=20, window=1, period_ns=p_ns, guard_ns=50000)
        results.append(run_case(cidx, pb, split64, clock_sync=True)); cidx += 1

# ================= GROUP 5: Clean Large-Span K=32 Incast (200 rounds = 12.8 GiB, zero drain spike!) =================
nodes5 = cab0_full[:5]
for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
    for tgt_tag, tgt in (("to1A", 0), ("to1B", 4)):
        pb = g.PlanBuilder(name=f"G5_{bk_tag}_incast_K32_{tgt_tag}_long", stage="wave3", pattern="incast_K32_long",
            backend=bk_name, rank_size=40, card_class_tag="A" if tgt == 0 else "B", intra_inter_ratio="1:0",
            use_shared_qp=1 if bk_tag == "urma" else 0, qp_6p=16 if bk_tag == "urma" else 0, qp_2p=8 if bk_tag == "urma" else 0,
            max_send_cores=16, warmup_rounds=20, measured_rounds=200, window_rounds=20)
        for s in range(8, 40):
            if bk_tag == "urma":
                pb.add_clos_split_flow(s, tgt, 2048 * 1024, (3, 1), (0, 3), (16, 1), 3, 1)
            else:
                pb.add_flow(s, tgt, 2048 * 1024, core_count=4)
        results.append(run_case(cidx, pb, nodes5)); cidx += 1

summary = {
    "idle_map": idle_map,
    "cab0_full": [w["idx"] for w in cab0_full],
    "cab1_full": [w["idx"] for w in cab1_full],
    "pod_max_np": pod_np,
    "cases": results,
}
with open(f"{RUN_DIR}/summary/wave3_results.json", "w", encoding="utf-8") as fp:
    json.dump(summary, fp, indent=2, ensure_ascii=False)
print("WAVE3_SUMMARY=" + json.dumps(summary, ensure_ascii=False))
'''

    rc, so, se = run(
        ssh_base(key_path) + [
            f"bash -c 'set -euo pipefail; cat > {TMP_ROOT}/run_wave3_full_pod.py; chmod +x {TMP_ROOT}/run_wave3_full_pod.py; echo RUNNER_OK'"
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
        f"python3 -u {TMP_ROOT}/run_wave3_full_pod.py'"
    ]
    rc, so, se = run(exec_cmd, timeout=580)
    if rc != 0:
        sys.stderr.write(f"wave3 rc={rc}\nso={so[-1200:]}\nse={se[-1200:]}\n")
        sys.exit(rc)

    for ln in reversed(so.splitlines()):
        if ln.startswith(("WAVE3_SUMMARY=", "WAVE3_BUSY=")):
            print(ln[:60000])
            return
    sys.stderr.write("no summary line\n" + so[-1500:] + "\n")
    sys.exit(5)


if __name__ == "__main__":
    main()
