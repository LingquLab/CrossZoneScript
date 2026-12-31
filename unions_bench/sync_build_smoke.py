import glob, io, json, os, pathlib, re, shutil, subprocess, sys, tarfile

SSH_HOST = "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
SSH_PORT = "31837"
JOB_NAME = "ma-job-438bc214-cfc9-4924-9c12-4203719058b2"
NFS_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_unions_bench"
NFS_INSTALL = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr_unions_v1"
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


def run(cmd, timeout=240, stdin_bytes=None):
    p = subprocess.run(cmd, input=stdin_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    return p.returncode, clean(p.stdout.decode("utf-8", "replace")), clean(p.stderr.decode("utf-8", "replace"))


def main():
    bench_src = pathlib.Path(__file__).resolve().parent / "src"
    key_path = find_key()

    # 1. Stream only tools/unions_bench (~30KB) into NFS_REPO/tools/unions_bench
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for root, _, files in os.walk(bench_src):
            rel = pathlib.Path(root).relative_to(bench_src)
            for fn in files:
                full = pathlib.Path(root) / fn
                arc = (rel / fn).as_posix()
                tf.add(full, arcname=arc)
    rc, so, se = run(
        ssh_base(key_path) + [
            f"bash -c 'set -euo pipefail; mkdir -p {NFS_REPO}/tools/unions_bench; tar -xzf - -C {NFS_REPO}/tools/unions_bench; chmod +x {NFS_REPO}/tools/unions_bench/build.sh {NFS_REPO}/tools/unions_bench/scripts/*.sh {NFS_REPO}/tools/unions_bench/scripts/*.py 2>/dev/null || true; echo SYNC_OK'"
        ],
        timeout=60,
        stdin_bytes=buf.getvalue(),
    )
    if rc != 0 or "SYNC_OK" not in so:
        sys.stderr.write(f"sync failed rc={rc} so={so[-400:]} se={se[-400:]}\n")
        sys.exit(2)

    remote_tpl = r"""bash -c '
set -euo pipefail
export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2
export TILEXR_SOC_NAME=Ascend950
export PYTHONPYCACHEPREFIX=__TMP_ROOT__/pycache
mkdir -p __TMP_ROOT__/build_bench __TMP_ROOT__/smoke/mem_out __TMP_ROOT__/smoke/urma_out

cd __NFS_REPO__
source scripts/common_env.sh

cmake -S __NFS_REPO__/tools/unions_bench -B __TMP_ROOT__/build_bench \
  -DTILEXR_INSTALL_PREFIX=__NFS_INSTALL__ \
  -DTILEXR_UNIONS_ENABLE_SIMT=OFF \
  -DCMAKE_INSTALL_PREFIX=__NFS_INSTALL__ > __TMP_ROOT__/build_bench.log 2>&1
cmake --build __TMP_ROOT__/build_bench -j32 >> __TMP_ROOT__/build_bench.log 2>&1
cmake --install __TMP_ROOT__/build_bench >> __TMP_ROOT__/build_bench.log 2>&1
echo "STAGE_BENCH_OK=1"

python3 - <<PY
import sys
sys.path.insert(0, "__NFS_REPO__/tools/unions_bench/scripts")
import gen_traffic_plans as g
p1 = g.PlanBuilder(name="smoke_mem_2p", stage="smoke", pattern="smoke_mem_2p", backend="MEM_WRITE",
    rank_size=2, use_shared_qp=0, qp_6p=0, qp_2p=0, verify_data=1, warmup_rounds=2, measured_rounds=10, window_rounds=2)
p1.add_flow(0, 1, 1024*1024, core_count=4)
p1.write("__TMP_ROOT__/smoke")

p2 = g.PlanBuilder(name="smoke_urma_2p", stage="smoke", pattern="smoke_urma_2p", backend="URMA_PUT",
    rank_size=2, use_shared_qp=1, qp_6p=16, qp_2p=8, verify_data=1, warmup_rounds=2, measured_rounds=10, window_rounds=2)
p2.add_flow(0, 1, 4*1024*1024, core_count=4, qp_begin=0, qp_count=4)
p2.write("__TMP_ROOT__/smoke")
PY

LOCAL_IP=$(hostname -I | awk "{print \$1}")
export LD_LIBRARY_PATH=__NFS_INSTALL__/lib64:__NFS_INSTALL__/lib:/usr/local/Ascend/driver/lib64/driver:${LD_LIBRARY_PATH:-}

export TILEXR_ENABLE_UDMA=0
export TILEXR_COMM_ID="${LOCAL_IP}:12501"
mpirun --allow-run-as-root -np 2 -x LD_LIBRARY_PATH -x TILEXR_ENABLE_UDMA -x TILEXR_COMM_ID -x ASCEND_HOME_PATH \
  __NFS_INSTALL__/bin/tilexr_unions_bench --plan __TMP_ROOT__/smoke/smoke_mem_2p.plan --output-dir __TMP_ROOT__/smoke/mem_out --verify > __TMP_ROOT__/smoke_mem.log 2>&1
echo "SMOKE_MEM_OK=1"
grep "TILEXR_UNIONS_BENCH " __TMP_ROOT__/smoke_mem.log

export TILEXR_ENABLE_UDMA=1
export TILEXR_UDMA_SHARED_QP_COUNT=24
export TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT=16
export TILEXR_COMM_ID="${LOCAL_IP}:12502"
mpirun --allow-run-as-root -np 2 -x LD_LIBRARY_PATH -x TILEXR_ENABLE_UDMA -x TILEXR_UDMA_SHARED_QP_COUNT -x TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT -x TILEXR_COMM_ID -x ASCEND_HOME_PATH \
  __NFS_INSTALL__/bin/tilexr_unions_bench --plan __TMP_ROOT__/smoke/smoke_urma_2p.plan --output-dir __TMP_ROOT__/smoke/urma_out --verify > __TMP_ROOT__/smoke_urma.log 2>&1
echo "SMOKE_URMA_OK=1"
grep "TILEXR_UNIONS_BENCH " __TMP_ROOT__/smoke_urma.log

python3 - <<PY
import json
ri = json.load(open("/etc/hccl_rootinfo.json", encoding="utf-8"))
for idx in (0, 4):
    r = ri["rank_list"][idx]
    lv_sum = [{"nl": lv.get("net_layer"), "pid": lv.get("plane_id"), "at": lv.get("addr_type"), "n": len(lv.get("port_list", []))} for lv in r.get("level_list", [])]
    print("ROOTINFO_R" + str(idx) + "=" + json.dumps(lv_sum, ensure_ascii=False))
PY
'"""
    remote_sh = (remote_tpl
        .replace("__NFS_REPO__", NFS_REPO)
        .replace("__NFS_INSTALL__", NFS_INSTALL)
        .replace("__TMP_ROOT__", TMP_ROOT))

    rc, so, se = run(ssh_base(key_path) + [remote_sh], timeout=240)
    if rc != 0:
        _, diag, _ = run(
            ssh_base(key_path) + [
                "bash -c 'for f in build_bench.log smoke_mem.log smoke_urma.log; do echo \"===$f===\"; tail -n 35 " + TMP_ROOT + "/$f 2>/dev/null || echo NONE; done'"
            ],
            timeout=30,
        )
        idx = diag.find("===build_bench.log===")
        if idx >= 0:
            diag = diag[idx:]
        sys.stderr.write(f"rc={rc}\n{diag[-2700:]}\n")
        sys.exit(rc)

    keep = [ln for ln in so.splitlines() if ln.startswith(("STAGE_", "SMOKE_", "TILEXR_UNIONS_BENCH ", "ROOTINFO_"))]
    print("\n".join(keep)[:16000])


if __name__ == "__main__":
    main()
