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
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-i", key_path, "-p", SSH_PORT, SSH_HOST,
    ]


def run(cmd, timeout=540, stdin_bytes=None):
    p = subprocess.run(cmd, input=stdin_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    return p.returncode, clean(p.stdout.decode("utf-8", "replace")), clean(p.stderr.decode("utf-8", "replace"))


def main():
    bench_src = pathlib.Path(__file__).resolve().parent / "src"
    key_path = find_key()

    # 1. Sync updated tools/unions_bench (~30KB)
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

    # 2. Rebuild host binary (~4s) + refresh NFS on w1,w8 + run Wave 1 (Stage 0 + Stage 1 + Stage 2 on 24P: w0, w1, w8)
    remote_runner = r'''#!/usr/bin/env python3
import json, os, re, statistics, subprocess, sys, time

NFS_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_unions_bench"
NFS_INSTALL = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr_unions_v1"
RUN_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261231_144401_ma-job-438bc214-cfc9-4924-9c12-4203719058b2"
TMP_ROOT = "/tmp/tilexr/admin/ma-job-438bc214-cfc9-4924-9c12-4203719058b2"
BIN = f"{NFS_INSTALL}/bin/tilexr_unions_bench"

sys.path.insert(0, f"{NFS_REPO}/tools/unions_bench/scripts")
import gen_traffic_plans as g

import socket
hosts = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
assert len(hosts) == 16, f"expected 16 workers, got {len(hosts)}"
w0, w1, w8 = [socket.gethostbyname(hosts[i]) for i in (0, 1, 8)]
host_spec = f"{w0}:8,{w1}:8,{w8}:8"
local_ip = w0

# Refresh NFS directory cache on w1, w8
for h in (w1, w8):
    subprocess.run(
        ["ssh", "-n", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-p", "2222", h,
         f"ls {NFS_INSTALL}/bin {NFS_INSTALL}/lib64 >/dev/null 2>&1 || true"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15
    )

# Also dump sanitized topology check on worker-0 vs worker-1 vs worker-8 (super_pod_id / pod check via hostname or /etc/hccl_rootinfo.json)
ri_detail = {}
try:
    ri = json.load(open("/etc/hccl_rootinfo.json", encoding="utf-8"))
    r0 = ri["rank_list"][0]
    ri_detail["r0_level_keys"] = [sorted(list(lv.keys())) for lv in r0.get("level_list", [])]
    ri_detail["r0_levels"] = []
    for lv in r0.get("level_list", []):
        entry = {"net_layer": lv.get("net_layer")}
        for k in ("port_count", "plane_count", "rank_addr_list"):
            if k in lv:
                if k == "rank_addr_list":
                    entry["addrs"] = [{"at": a.get("addr_type"), "pid": a.get("plane_id"), "ports": a.get("port_list") or a.get("port_count")} for a in lv[k]]
                else:
                    entry[k] = lv[k]
        ri_detail["r0_levels"].append(entry)
except Exception as e:
    ri_detail["err"] = str(e)

# Check hccn_tool subcommands on this driver
p_hh = subprocess.run(["bash", "-c", "hccn_tool -h 2>&1 | grep -iE 'bandwidth|stat|link|pfc' | head -n 12"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
ri_detail["hccn_cmds"] = p_hh.stdout.strip().splitlines()

plan_dir = f"{RUN_DIR}/summary/wave1_plans"
out_base = f"{RUN_DIR}/summary/wave1"
os.makedirs(plan_dir, exist_ok=True)
os.makedirs(out_base, exist_ok=True)

# 24P mapping: 0..7 = w0 (Cab0 Box0), 8..15 = w1 (Cab0 Box1), 16..23 = w8 (Cab1 Box0)
cases = []

def add_case(pb, verify=False):
    info = pb.write(plan_dir)
    cases.append((pb, info, verify))

# --- Stage 0: MEM single-card saturation (A=card0, B=card4) ---
# FM 1-port & 7-port on card0 (A) and card4 (B)
for src, cls in ((0, "A"), (4, "B")):
    p = g.PlanBuilder(name=f"s0_mem_fm1_{cls}", stage="stage0", pattern=f"mem_fm1_{cls}",
        backend="MEM_WRITE", rank_size=24, card_class_tag=cls, intra_inter_ratio="0:0",
        use_shared_qp=0, qp_6p=0, qp_2p=0, warmup_rounds=4, measured_rounds=40, window_rounds=10)
    p.add_flow(src, src ^ 1, 16 * 1024 * 1024, core_count=8)
    add_case(p, verify=(src == 0))

    p7 = g.PlanBuilder(name=f"s0_mem_fm7_{cls}", stage="stage0", pattern=f"mem_fm7_{cls}",
        backend="MEM_WRITE", rank_size=24, card_class_tag=cls, intra_inter_ratio="0:0",
        use_shared_qp=0, qp_6p=0, qp_2p=0, warmup_rounds=4, measured_rounds=40, window_rounds=10, max_send_cores=28)
    for d in [r for r in range(8) if r != src]:
        p7.add_flow(src, d, 8 * 1024 * 1024, core_count=4)
    add_case(p7)

# MEM Clos: intra-only, inter-only, 1:1 joint (core sweep 8/16/24 for A, 16 for B)
for cores in (8, 16, 24):
    p = g.PlanBuilder(name=f"s0_mem_clos_1to1_A_c{cores}", stage="stage0", pattern=f"mem_clos_1to1_A_c{cores}",
        backend="MEM_WRITE", rank_size=24, card_class_tag="A", intra_inter_ratio="1:1",
        use_shared_qp=0, qp_6p=0, qp_2p=0, warmup_rounds=4, measured_rounds=40, window_rounds=10, max_send_cores=cores)
    p.add_flow(0, 8, 16 * 1024 * 1024, core_count=cores // 2)
    p.add_flow(0, 16, 16 * 1024 * 1024, core_count=cores - cores // 2)
    add_case(p, verify=(cores == 16))

for tag, src, dsts, ratio in [
    ("mem_clos_intra_A", 0, [8], "1:0"),
    ("mem_clos_inter_A", 0, [16], "0:1"),
    ("mem_clos_intra_B", 4, [12], "1:0"),
    ("mem_clos_inter_B", 4, [20], "0:1"),
    ("mem_clos_1to1_B_c16", 4, [12, 20], "1:1"),
]:
    p = g.PlanBuilder(name=f"s0_{tag}", stage="stage0", pattern=tag,
        backend="MEM_WRITE", rank_size=24, card_class_tag="A" if src == 0 else "B",
        intra_inter_ratio=ratio, use_shared_qp=0, qp_6p=0, qp_2p=0,
        warmup_rounds=4, measured_rounds=40, window_rounds=10, max_send_cores=16)
    per_c = 16 // len(dsts)
    for d in dsts:
        p.add_flow(src, d, 16 * 1024 * 1024, core_count=per_c)
    add_case(p)

# --- Stage 0: URMA single-card saturation (3:1 bytes ratio; QP counts 16+8, 16+16, 24+8) ---
for qp6, qp2 in ((16, 8), (16, 16), (24, 8)):
    p = g.PlanBuilder(name=f"s0_urma_1to1_A_qp{qp6}p{qp2}", stage="stage0", pattern=f"urma_1to1_A_qp{qp6}p{qp2}",
        backend="URMA_PUT", rank_size=24, card_class_tag="A", intra_inter_ratio="1:1",
        clos6_clos2_bytes_ratio="3:1", use_shared_qp=1, qp_6p=qp6, qp_2p=qp2, max_send_cores=qp6 + qp2,
        warmup_rounds=4, measured_rounds=40, window_rounds=10)
    h6, h2 = qp6 // 2, qp2 // 2
    p.add_clos_split_flow(0, 8, 32 * 1024 * 1024, (3, 1), (0, h6), (qp6, h2), h6, h2)
    p.add_clos_split_flow(0, 16, 32 * 1024 * 1024, (3, 1), (h6, qp6 - h6), (qp6 + h2, qp2 - h2), qp6 - h6, qp2 - h2)
    add_case(p, verify=(qp6 == 16 and qp2 == 8))

# URMA intra-only, inter-only, only6p, only2p, B-class 1:1, and full-duplex 1:1 (using 16+8)
for tag, src, dsts, bratio, ratio, bidir in [
    ("urma_intra_A_16p8", 0, [8], (3, 1), "1:0", False),
    ("urma_inter_A_16p8", 0, [16], (3, 1), "0:1", False),
    ("urma_only6p_1to1_A", 0, [8, 16], (1, 0), "1:1", False),
    ("urma_only2p_1to1_A", 0, [8, 16], (0, 1), "1:1", False),
    ("urma_1to1_B_16p8", 4, [12, 20], (3, 1), "1:1", False),
    ("urma_bidir_intra_A", 0, [8], (3, 1), "1:0", True),
    ("urma_bidir_inter_A", 0, [16], (3, 1), "0:1", True),
    ("urma_bidir_1to1_A", 0, [8, 16], (3, 1), "1:1", True),
]:
    p = g.PlanBuilder(name=f"s0_{tag}", stage="stage0", pattern=tag,
        backend="URMA_PUT", rank_size=24, card_class_tag="A" if src == 0 else "B",
        intra_inter_ratio=ratio, clos6_clos2_bytes_ratio=f"{bratio[0]}:{bratio[1]}",
        use_shared_qp=1, qp_6p=16, qp_2p=8, max_send_cores=24,
        warmup_rounds=4, measured_rounds=40, window_rounds=10)
    if len(dsts) == 1:
        p.add_clos_split_flow(src, dsts[0], 32 * 1024 * 1024, bratio, (0, 16), (16, 8), 16, 8)
        if bidir:
            p.add_clos_split_flow(dsts[0], src, 32 * 1024 * 1024, bratio, (0, 16), (16, 8), 16, 8)
    else:
        p.add_clos_split_flow(src, dsts[0], 32 * 1024 * 1024, bratio, (0, 8), (16, 4), 8, 4)
        p.add_clos_split_flow(src, dsts[1], 32 * 1024 * 1024, bratio, (8, 8), (20, 4), 8, 4)
        if bidir:
            p.add_clos_split_flow(dsts[0], src, 32 * 1024 * 1024, bratio, (0, 8), (16, 4), 8, 4)
            p.add_clos_split_flow(dsts[1], src, 32 * 1024 * 1024, bratio, (8, 8), (20, 4), 8, 4)
    add_case(p)

# --- Stage 2: Single-card 3-way joint egress (FM + Intra-Clos + Inter-Clos) for A & B, MEM & URMA ---
for bk, shared, q6, q2 in [("MEM_WRITE", 0, 0, 0), ("URMA_PUT", 1, 16, 8)]:
    bk_s = "mem" if bk == "MEM_WRITE" else "urma"
    for src, cls in ((0, "A"), (4, "B")):
        for fm_cnt in (1, 4, 7):
            p = g.PlanBuilder(name=f"s2_{bk_s}_joint_{cls}_fm{fm_cnt}", stage="stage2",
                pattern=f"{bk_s}_joint_{cls}_fm{fm_cnt}", backend=bk, rank_size=24,
                card_class_tag=cls, intra_inter_ratio="1:1",
                use_shared_qp=shared, qp_6p=q6, qp_2p=q2, max_send_cores=24,
                warmup_rounds=4, measured_rounds=40, window_rounds=10)
            d_intra = 8 + src
            d_inter = 16 + src
            if bk == "MEM_WRITE":
                p.add_flow(src, d_intra, 16 * 1024 * 1024, core_count=6)
                p.add_flow(src, d_inter, 16 * 1024 * 1024, core_count=6)
                fm_targets = [r for r in range(8) if r != src][:fm_cnt]
                for d in fm_targets:
                    p.add_flow(src, d, 8 * 1024 * 1024, core_count=1)
            else:
                p.add_clos_split_flow(src, d_intra, 24 * 1024 * 1024, (3, 1), (0, 8), (16, 4), 8, 4)
                p.add_clos_split_flow(src, d_inter, 24 * 1024 * 1024, (3, 1), (8, 8), (20, 4), 8, 4)
                fm_targets = [r for r in range(8) if r != src][:fm_cnt]
                for idx, d in enumerate(fm_targets):
                    p.add_flow(src, d, 8 * 1024 * 1024, core_count=1, qp_begin=idx % 16, qp_count=1, plane=g.PLANE_FM)
            add_case(p)

# Refresh NFS directory cache on w1, w8 AFTER plans are written so all workers see .plan files
for h in (w1, w8):
    subprocess.run(
        ["ssh", "-n", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-p", "2222", h,
         f"ls {NFS_INSTALL}/bin {plan_dir} >/dev/null 2>&1 || true"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15
    )

# Execute all cases sequentially with unique ports
results = []
ld_path = f"{NFS_INSTALL}/lib64:{NFS_INSTALL}/lib:/usr/local/Ascend/driver/lib64/driver:" + os.environ.get("LD_LIBRARY_PATH", "")

for idx, (pb, info, do_verify) in enumerate(cases):
    port = 13100 + idx
    case_out = f"{out_base}/{pb.name}"
    os.makedirs(case_out, exist_ok=True)
    env = os.environ.copy()
    env["LD_LIBRARY_PATH"] = ld_path
    env["ASCEND_HOME_PATH"] = "/usr/local/Ascend/cann-9.2.2"
    env["TILEXR_COMM_ID"] = f"{local_ip}:{port}"
    env["TILEXR_ENABLE_UDMA"] = "1" if pb.is_urma else "0"
    x_vars = ["-x", "LD_LIBRARY_PATH", "-x", "ASCEND_HOME_PATH", "-x", "TILEXR_COMM_ID", "-x", "TILEXR_ENABLE_UDMA"]
    if pb.is_urma and pb.use_shared_qp:
        env["TILEXR_UDMA_SHARED_QP_COUNT"] = str(pb.qp_6p + pb.qp_2p)
        env["TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"] = str(pb.qp_6p)
        x_vars += ["-x", "TILEXR_UDMA_SHARED_QP_COUNT", "-x", "TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"]

    cmd = [
        "/usr/local/openmpi/bin/mpirun", "--allow-run-as-root",
        "--mca", "routed", "direct",
        "--mca", "plm_rsh_args", "-p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null",
        "--map-by", "ppr:8:node",
        "-H", host_spec, "-np", "24",
        *x_vars,
        BIN, "--plan", f"{plan_dir}/{pb.name}.plan", "--output-dir", case_out,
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
    send_rows = [r for r in rows if r.get("send_bytes_per_round", 0) > 0]
    sum_recv_bw = round(sum(r["e2e_goodput_GBps_median"] for r in recv_rows), 2)
    per_recv = {r["rank"]: round(r["e2e_goodput_GBps_median"], 2) for r in recv_rows}
    per_send = {r["rank"]: round(r["e2e_goodput_GBps_median"], 2) for r in send_rows}
    verify_ok = all(r.get("data_verify_pass", False) for r in rows) if rows else False
    rec = {
        "name": pb.name,
        "rc": p.returncode,
        "sec": round(dt, 2),
        "verify": verify_ok,
        "sum_recv_GBps": sum_recv_bw,
        "recv_GBps": per_recv,
        "send_GBps": per_send,
    }
    if p.returncode != 0:
        rec["err"] = (p.stderr.decode("utf-8", "replace") + "\n" + so)[-300:]
    results.append(rec)

summary = {"rootinfo": ri_detail, "cases": results}
with open(f"{RUN_DIR}/summary/wave1_results.json", "w", encoding="utf-8") as fp:
    json.dump(summary, fp, indent=2, ensure_ascii=False)
print("WAVE1_SUMMARY=" + json.dumps(summary, ensure_ascii=False))
'''

    # Upload remote_runner to TMP_ROOT and execute
    upload_rc, upload_so, upload_se = run(
        ssh_base(key_path) + [
            f"bash -c 'set -euo pipefail; cat > {TMP_ROOT}/run_wave1.py; chmod +x {TMP_ROOT}/run_wave1.py; echo RUNNER_OK'"
        ],
        timeout=30,
        stdin_bytes=remote_runner.encode("utf-8"),
    )
    if upload_rc != 0 or "RUNNER_OK" not in upload_so:
        sys.stderr.write(f"runner upload failed rc={upload_rc} se={upload_se[-400:]}\n")
        sys.exit(3)

    exec_cmd = ssh_base(key_path) + [
        f"bash -c '"
        f"set -euo pipefail; "
        f"export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2; "
        f"export TILEXR_SOC_NAME=Ascend950; "
        f"cd {NFS_REPO}; source scripts/common_env.sh; "
        f"python3 {TMP_ROOT}/run_wave1.py'"
    ]
    rc, so, se = run(exec_cmd, timeout=540)
    if rc != 0:
        sys.stderr.write(f"wave1 rc={rc}\nso={so[-1200:]}\nse={se[-1200:]}\n")
        sys.exit(rc)

    for ln in so.splitlines():
        if ln.startswith("WAVE1_SUMMARY="):
            print(ln[:60000])
            return
    sys.stderr.write("WAVE1_SUMMARY not found\n" + so[-1500:] + "\n")
    sys.exit(5)


if __name__ == "__main__":
    main()
