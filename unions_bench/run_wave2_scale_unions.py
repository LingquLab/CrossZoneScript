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


def run(cmd, timeout=540, stdin_bytes=None):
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

if len(cab0_full) < 4:
    print("WAVE2_BUSY=" + json.dumps({"idle_map": idle_map}, ensure_ascii=False))
    sys.exit(0)

plan_dir = f"{RUN_DIR}/summary/wave2_plans"
out_base = f"{RUN_DIR}/summary/wave2"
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
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(use_nodes)) as ex:
        list(ex.map(_ls, use_nodes))

def run_case(idx, pb, use_nodes, extra_env=None, clock_sync=False, timeout_s=90):
    pb.write(plan_dir)
    refresh_nfs(use_nodes)
    case_out = f"{out_base}/{pb.name}"
    os.makedirs(case_out, exist_ok=True)
    host_spec = ",".join(f"{w['ip']}:8" for w in use_nodes)
    np = len(use_nodes) * 8
    comm_host = use_nodes[0]["ip"]
    port = 15100 + idx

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

def build_all2all(name, bk, rank_size, active_ranks, msg_per_peer, pacing="CONTINUOUS",
                  warmup=6, measured=40, window=10, period_ns=2000000, guard_ns=50000,
                  exclude_same_box=True, ratio="1:0", group_mode="all"):
    is_u = bk.startswith("URMA")
    pb = g.PlanBuilder(name=name, stage="wave2", pattern=name, backend=bk, rank_size=rank_size,
        pacing=pacing, card_class_tag=group_mode, intra_inter_ratio=ratio,
        use_shared_qp=1 if is_u else 0, qp_6p=16 if is_u else 0, qp_2p=8 if is_u else 0,
        max_send_cores=24, warmup_rounds=warmup, measured_rounds=measured, window_rounds=window,
        period_ns=period_ns, guard_ns=guard_ns)
    for src in active_ranks:
        dsts = [d for d in active_ranks if d != src and (not exclude_same_box or (d // 8 != src // 8))]
        if group_mode == "group":
            dsts = [d for d in dsts if (d % 8) == (src % 8)]
        if not dsts:
            continue
        if is_u:
            # 3:1 bytes split across 1 Clos6 QP (0..15) + 1 Clos2 QP (16..23) per peer -> strict 1-to-1 SQ-to-AIV, 2 slots/peer!
            for idx_d, dst in enumerate(dsts):
                q6 = idx_d % 16
                q2 = 16 + (idx_d % 8)
                pb.add_clos_split_flow(src, dst, msg_per_peer, (3, 1), (q6, 1), (q2, 1), 1, 1)
        else:
            cores_per = max(1, min(4, 24 // max(1, len(dsts))))
            for dst in dsts:
                pb.add_flow(src, dst, msg_per_peer, core_count=cores_per)
    return pb

results = []
cidx = 0
nodes2 = cab0_full[:2]
nodes4 = cab0_full[:4]
nodes5 = cab0_full[:min(5, len(cab0_full))]
nodes6 = cab0_full[:min(6, len(cab0_full))]

# ========== PART 1A: Crack the 1.45 TB/s Box Egress Ceiling (Box0 -> 4 Boxes vs Box0 -> 1 Box) ==========
if len(nodes5) >= 5:
    for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
        pb = g.PlanBuilder(name=f"P1_{bk_tag}_box0_to_4boxes_8all", stage="wave2", pattern="box_egress_spread",
            backend=bk_name, rank_size=40, card_class_tag="8all", intra_inter_ratio="1:0",
            use_shared_qp=1 if bk_tag == "urma" else 0, qp_6p=16 if bk_tag == "urma" else 0, qp_2p=8 if bk_tag == "urma" else 0,
            max_send_cores=24, warmup_rounds=6, measured_rounds=60, window_rounds=10)
        # Rank s in box 0 (0..7) sends to box (1 + s//2), local_id s -> 0,1->box1; 2,3->box2; 4,5->box3; 6,7->box4
        for s in range(8):
            dst = (1 + (s // 2)) * 8 + s
            if bk_tag == "urma":
                pb.add_clos_split_flow(s, dst, 32 * 1024 * 1024, (3, 1), (0, 16), (16, 8), 16, 8)
            else:
                pb.add_flow(s, dst, 32 * 1024 * 1024, core_count=24)
        results.append(run_case(cidx, pb, nodes5)); cidx += 1

    # Also test Box0 k=2 (0,1->box1) and k=6 (0..5->box1) in URMA to map exact k=1,2,4,6,8 curve
    for k_tag, srcs in (("k2A", [0, 1]), ("k6", [0, 1, 2, 3, 4, 5])):
        pb = g.PlanBuilder(name=f"P1_urma_box0_1box_{k_tag}", stage="wave2", pattern="box_egress_curve",
            backend="URMA_PUT", rank_size=16, card_class_tag=k_tag, intra_inter_ratio="1:0",
            use_shared_qp=1, qp_6p=16, qp_2p=8, max_send_cores=24,
            warmup_rounds=6, measured_rounds=60, window_rounds=10)
        for s in srcs:
            pb.add_clos_split_flow(s, s + 8, 32 * 1024 * 1024, (3, 1), (0, 16), (16, 8), 16, 8)
        results.append(run_case(cidx, pb, nodes2)); cidx += 1

# ========== PART 1B: K-to-1 Incast Scaling & Aligned Burst (K=8, 16, 32 -> 1A / 1B) on 40P ==========
if len(nodes5) >= 5:
    # Senders from boxes 1..4 (ranks 8..39 = 32 senders!) -> target rank 0 (A) or rank 4 (B)
    for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
        for K, tgt_tag, tgt, pacing, msg_kb in [
            (8,  "to1A", 0, "CONTINUOUS", 4096),
            (16, "to1A", 0, "CONTINUOUS", 4096),
            (32, "to1A", 0, "CONTINUOUS", 2048),
            (32, "to1B", 4, "CONTINUOUS", 2048),
            (32, "to1A", 0, "ALIGNED_BURST", 1024),
            (32, "to1A", 0, "ALIGNED_BURST", 64),
        ]:
            is_burst = (pacing == "ALIGNED_BURST")
            pb = g.PlanBuilder(name=f"P2_{bk_tag}_incast_K{K}_{tgt_tag}_{'burst' if is_burst else 'cont'}_{msg_kb}K",
                stage="wave2", pattern="incast_scale", backend=bk_name, rank_size=40,
                pacing=pacing, card_class_tag="A" if tgt == 0 else "B", intra_inter_ratio="1:0",
                use_shared_qp=1 if bk_tag == "urma" else 0, qp_6p=16 if bk_tag == "urma" else 0, qp_2p=8 if bk_tag == "urma" else 0,
                max_send_cores=16, warmup_rounds=4, measured_rounds=20 if is_burst else 40,
                window_rounds=1 if is_burst else 10, period_ns=2000000, guard_ns=50000)
            # Pick K senders spread evenly across boxes 1..4 (ranks 8..39)
            senders = [8 + (i % 4) * 8 + (i // 4) for i in range(K)]
            for s in senders:
                if bk_tag == "urma":
                    # 3 Clos6 + 1 Clos2 = 4 slots/sender -> 32*4 = 128 slots << 512!
                    pb.add_clos_split_flow(s, tgt, msg_kb * 1024, (3, 1), (0, 3), (16, 1), 3, 1)
                else:
                    pb.add_flow(s, tgt, msg_kb * 1024, core_count=4)
            results.append(run_case(cidx, pb, nodes5, clock_sync=is_burst)); cidx += 1

# ========== PART 1C: Cabinet-0 All2All Scaling (16P, 32P, 48P) & Message Size Sweep S* ==========
for scale_nodes, msg_kb in [(nodes2, 8192), (nodes4, 2048)]:
    np = len(scale_nodes) * 8
    for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
        pb = build_all2all(f"P3_{bk_tag}_cab0_a2a_{np}p_all", bk_name, np, list(range(np)), msg_kb * 1024)
        results.append(run_case(cidx, pb, scale_nodes)); cidx += 1

if len(nodes6) >= 6:
    for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
        pb = build_all2all(f"P3_{bk_tag}_cab0_a2a_48p_all", bk_name, 48, list(range(48)), 1536 * 1024)
        results.append(run_case(cidx, pb, nodes6)); cidx += 1

# 32P All2All: group mode + pure-A vs pure-B + Message Size Sweep S* (64K, 256K, 1M, 4M)
for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
    pb = build_all2all(f"P3_{bk_tag}_cab0_a2a_32p_group", bk_name, 32, list(range(32)), 8192 * 1024, group_mode="group")
    results.append(run_case(cidx, pb, nodes4)); cidx += 1

for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
    for sz_kb in (64, 256, 1024):
        pb = build_all2all(f"P4_{bk_tag}_cab0_a2a_32p_S{sz_kb}K", bk_name, 32, list(range(32)), sz_kb * 1024,
            warmup=6, measured=60, window=10)
        results.append(run_case(cidx, pb, nodes4)); cidx += 1

# ========== PART 1D: Skewed Hot-Spot + Dual-Layer Victim (FM Victim + Clos Victim) at 32P ==========
# Box 0..3 (32P): Ranks 16..31 (16 cards) blast rank 8 (Hotspot in Box 1) -> Victim 1 (FM: rank 9->10 in Box 1), Victim 2 (Clos: rank 0->11 in Box 1)
for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
    pb = g.PlanBuilder(name=f"P5_{bk_tag}_victim_hotspot_32p", stage="wave2", pattern="victim_hotspot",
        backend=bk_name, rank_size=32, card_class_tag="MIX", intra_inter_ratio="1:0",
        use_shared_qp=1 if bk_tag == "urma" else 0, qp_6p=16 if bk_tag == "urma" else 0, qp_2p=8 if bk_tag == "urma" else 0,
        max_send_cores=16, warmup_rounds=6, measured_rounds=50, window_rounds=10)
    # 16 attackers (ranks 16..31) blast rank 8
    for att in range(16, 32):
        if bk_tag == "urma":
            pb.add_clos_split_flow(att, 8, 4 * 1024 * 1024, (3, 1), (0, 3), (16, 1), 3, 1)
        else:
            pb.add_flow(att, 8, 4 * 1024 * 1024, core_count=4)
    # Clos Victim: rank 0 (Box 0) -> rank 11 (same Box 1 as hotspot 8, different card!)
    if bk_tag == "urma":
        pb.add_clos_split_flow(0, 11, 32 * 1024 * 1024, (3, 1), (0, 12), (16, 4), 12, 4, role=g.ROLE_VICTIM)
    else:
        pb.add_flow(0, 11, 32 * 1024 * 1024, core_count=16, role=g.ROLE_VICTIM)
    # FM Victim (MEM only, or URMA via Clos if not 39-QP): rank 9 -> rank 10 inside Box 1
    if bk_tag == "mem":
        pb.add_flow(9, 10, 16 * 1024 * 1024, core_count=4, plane=g.PLANE_FM, role=g.ROLE_VICTIM)
    results.append(run_case(cidx, pb, nodes4)); cidx += 1

# ========== PART 2 (AUTO-TRIGGERED IF CABINET 1 HAS IDLE NODES!) ==========
if len(cab1_full) >= 4 and len(cab0_full) >= 4:
    # Full-speed Split 64P (32P Cab0 + 32P Cab1) vs Pure Inter-Cab Bipartite 64P!
    split64 = cab0_full[:4] + cab1_full[:4]
    for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
        pb = build_all2all(f"P6_{bk_tag}_split64p_all", bk_name, 64, list(range(64)), 1024 * 1024, ratio="1:1")
        results.append(run_case(cidx, pb, split64, timeout_s=110)); cidx += 1

    # Full-speed Split 32P (16P Cab0 + 16P Cab1) for direct apples-to-apples vs Cab0-only 32P!
    split32 = cab0_full[:2] + cab1_full[:2]
    for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
        pb = build_all2all(f"P6_{bk_tag}_split32p_all", bk_name, 32, list(range(32)), 2048 * 1024, ratio="1:1")
        results.append(run_case(cidx, pb, split32, timeout_s=100)); cidx += 1

    # If ALL 16 boxes (128P) idle: run Single-Cab 64P + Full 128P All2All!
    if len(cab0_full) == 8 and len(cab1_full) == 8:
        all128 = cab0_full + cab1_full
        for bk_tag, bk_name in (("urma", "URMA_PUT"), ("mem", "MEM_WRITE")):
            pb = build_all2all(f"P7_{bk_tag}_cab0_64p_all", bk_name, 64, list(range(64)), 1024 * 1024, ratio="1:0")
            results.append(run_case(cidx, pb, cab0_full, timeout_s=110)); cidx += 1
            pb = build_all2all(f"P7_{bk_tag}_full128p_all", bk_name, 128, list(range(128)), 512 * 1024, ratio="1:1")
            results.append(run_case(cidx, pb, all128, timeout_s=120)); cidx += 1

summary = {
    "idle_map": idle_map,
    "cab0_full": [w["idx"] for w in cab0_full],
    "cab1_full": [w["idx"] for w in cab1_full],
    "cases": results,
}
with open(f"{RUN_DIR}/summary/wave2_results.json", "w", encoding="utf-8") as fp:
    json.dump(summary, fp, indent=2, ensure_ascii=False)
print("WAVE2_SUMMARY=" + json.dumps(summary, ensure_ascii=False))
'''

    rc, so, se = run(
        ssh_base(key_path) + [
            f"bash -c 'set -euo pipefail; cat > {TMP_ROOT}/run_wave2_scale_unions.py; chmod +x {TMP_ROOT}/run_wave2_scale_unions.py; echo RUNNER_OK'"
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
        f"python3 -u {TMP_ROOT}/run_wave2_scale_unions.py'"
    ]
    rc, so, se = run(exec_cmd, timeout=540)
    if rc != 0:
        sys.stderr.write(f"wave2 rc={rc}\nso={so[-1200:]}\nse={se[-1200:]}\n")
        sys.exit(rc)

    for ln in reversed(so.splitlines()):
        if ln.startswith(("WAVE2_SUMMARY=", "WAVE2_BUSY=")):
            print(ln[:60000])
            return
    sys.stderr.write("no summary line\n" + so[-1500:] + "\n")
    sys.exit(5)


if __name__ == "__main__":
    main()
