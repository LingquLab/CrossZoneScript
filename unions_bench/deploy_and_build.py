import glob
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile

SSH_HOST = "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
SSH_PORT = "31837"
JOB_NAME = "ma-job-438bc214-cfc9-4924-9c12-4203719058b2"
NFS_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_unions_bench"
NFS_INSTALL = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr_unions_v1"
TMP_ROOT = f"/tmp/tilexr/admin/{JOB_NAME}"


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s.replace("\r\n", "\n").replace("\r", "\n"))


def find_key() -> str:
    home = os.path.expanduser("~")
    for k in sorted(glob.glob(os.path.join(home, ".ssh", "*public_huabei3_fp8*"))):
        if not k.endswith(".pub") and os.path.isfile(k):
            return k
    raise RuntimeError("SSH key public_huabei3_fp8 not found")


def ssh_base(key_path: str):
    ssh_bin = shutil.which("ssh")
    if not ssh_bin:
        raise RuntimeError("ssh not found")
    return [
        ssh_bin,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-i", key_path,
        "-p", SSH_PORT,
        SSH_HOST,
    ]


def run(cmd, timeout=300, stdin_bytes=None):
    p = subprocess.run(
        cmd,
        input=stdin_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    return p.returncode, clean(p.stdout.decode("utf-8", "replace")), clean(p.stderr.decode("utf-8", "replace"))


def main():
    script_dir = pathlib.Path(__file__).resolve().parent
    bench_src = script_dir / "src"
    assert bench_src.is_dir(), f"missing {bench_src}"

    key_path = find_key()
    git_bin = shutil.which("git")
    assert git_bin, "git not found on green"

    # 1. Shallow clone TileXR on green local cache (reused across runs)
    cache_dir = pathlib.Path(os.path.expanduser("~")) / ".cache" / "tilexr_unions_src"
    cache_dir.parent.mkdir(parents=True, exist_ok=True)
    if not (cache_dir / ".git").exists():
        if cache_dir.exists():
            shutil.rmtree(cache_dir)
        rc, so, se = run([git_bin, "clone", "--depth", "1", "https://github.com/LingquLab/TileXR.git", str(cache_dir)], timeout=180)
        if rc != 0:
            print(json.dumps({"stage": "git_clone", "rc": rc, "err": se[-600:]}, ensure_ascii=False))
            sys.exit(2)
    else:
        run([git_bin, "-C", str(cache_dir), "pull", "--ff-only"], timeout=60)

    rc_rev, rev_out, _ = run([git_bin, "-C", str(cache_dir), "rev-parse", "--short", "HEAD"], timeout=15)
    tilexr_rev = rev_out.strip() if rc_rev == 0 else "unknown"

    # 2. Pack TileXR (excluding heavy/unneeded dirs) + overlay tools/unions_bench in memory tar.gz
    exclude_top = {".git", "op-simulator", "reference", "docs", "3rdparty", "integrations", "examples"}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for root, dirs, files in os.walk(cache_dir):
            rel_root = pathlib.Path(root).relative_to(cache_dir)
            if rel_root.parts and rel_root.parts[0] in exclude_top:
                dirs[:] = []
                continue
            dirs[:] = [d for d in dirs if not (not rel_root.parts and d in exclude_top) and d != "__pycache__"]
            # skip existing tools/unions_bench if any
            if rel_root.parts[:2] == ("tools", "unions_bench"):
                dirs[:] = []
                continue
            for fn in files:
                full = pathlib.Path(root) / fn
                arc = (rel_root / fn).as_posix()
                tf.add(full, arcname=arc)
        # Overlay our unions_bench sources
        for root, dirs, files in os.walk(bench_src):
            rel_root = pathlib.Path(root).relative_to(bench_src)
            for fn in files:
                full = pathlib.Path(root) / fn
                arc = (pathlib.PurePosixPath("tools/unions_bench") / rel_root.as_posix() / fn).as_posix()
                tf.add(full, arcname=arc)
    tar_bytes = buf.getvalue()

    # 3. Stream tar.gz over ssh stdin into staging dir on SFS Turbo and swap atomically (immune to banner!)
    upload_cmd = ssh_base(key_path) + [
        f"bash -c 'set -euo pipefail; "
        f"STAGE={NFS_REPO}.staging.$$; "
        f"rm -rf \"$STAGE\"; mkdir -p \"$STAGE\"; "
        f"tar -xzf - -C \"$STAGE\"; "
        f"chmod +x \"$STAGE\"/scripts/*.sh \"$STAGE\"/tools/unions_bench/build.sh \"$STAGE\"/tools/unions_bench/scripts/*.sh \"$STAGE\"/tools/unions_bench/scripts/*.py 2>/dev/null || true; "
        f"rm -rf {NFS_REPO}.old; "
        f"if [ -d {NFS_REPO} ]; then mv {NFS_REPO} {NFS_REPO}.old; fi; "
        f"mv \"$STAGE\" {NFS_REPO}; "
        f"rm -rf {NFS_REPO}.old; "
        f"echo UPLOAD_OK'"
    ]
    rc, so, se = run(upload_cmd, timeout=180, stdin_bytes=tar_bytes)
    if rc != 0 or "UPLOAD_OK" not in so:
        print(json.dumps({"stage": "upload", "rc": rc, "tar_kb": len(tar_bytes)//1024, "so": so[-400:], "se": se[-400:]}, ensure_ascii=False))
        sys.exit(3)

    # 4. On worker-0: inspect hccl_rootinfo level_list + SIMT headers + build core & unions_bench + run 2P MEM/URMA smoke
    build_script = rf"""bash -c '
set -euo pipefail
export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2
export TILEXR_SOC_NAME=Ascend950
export PYTHONPYCACHEPREFIX={TMP_ROOT}/pycache
mkdir -p {TMP_ROOT}/build_core {TMP_ROOT}/build_bench {TMP_ROOT}/smoke {NFS_INSTALL}

# A. Inspect rootinfo level_list & SIMT headers & hccn_tool -g -h
python3 - <<PY
import glob, json, os, subprocess
info = {{"tilexr_rev": "{tilexr_rev}", "tar_kb": {len(tar_bytes)//1024}}}
ri = json.load(open("/etc/hccl_rootinfo.json", encoding="utf-8"))
rlist = ri.get("rank_list", [])
for idx in (0, 4):
    if idx < len(rlist):
        r = rlist[idx]
        ll = []
        for lv in r.get("level_list", []):
            ll.append({{
                "net_layer": lv.get("net_layer"),
                "plane_id": lv.get("plane_id"),
                "addr_type": lv.get("addr_type"),
                "port_cnt": len(lv.get("port_list", [])) if isinstance(lv.get("port_list"), list) else lv.get("port_count"),
                "ports": lv.get("port_list", [])[:10] if isinstance(lv.get("port_list"), list) else None,
            }})
        info[f"r{{idx}}_levels"] = ll
p_simt = subprocess.run(["bash", "-c", "find /usr/local/Ascend/cann-9.2.2 -iname \"*simt*\" 2>/dev/null | head -n 10"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
info["simt_files"] = p_simt.stdout.decode("utf-8", "replace").strip().splitlines()
p_h = subprocess.run(["bash", "-c", "hccn_tool -g -h 2>&1 | grep -iE \"bandwidth|stat|link\" | head -n 10"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
info["hccn_help"] = p_h.stdout.decode("utf-8", "replace").strip().splitlines()
print("INFO_JSON=" + json.dumps(info, ensure_ascii=False))
PY

# B. Build TileXR core + diagnostics
cd {NFS_REPO}
source scripts/common_env.sh
cmake -S {NFS_REPO} -B {TMP_ROOT}/build_core \
  -DTILEXR_BUILD_DIAGNOSTICS=ON \
  -DTILEXR_BUILD_COLLECTIVES=OFF \
  -DTILEXR_BUILD_TESTS=OFF \
  -DBUILD_TESTING=OFF \
  -DCMAKE_INSTALL_PREFIX={NFS_INSTALL} > {TMP_ROOT}/build_core.log 2>&1
cmake --build {TMP_ROOT}/build_core -j64 >> {TMP_ROOT}/build_core.log 2>&1
cmake --install {TMP_ROOT}/build_core >> {TMP_ROOT}/build_core.log 2>&1
echo "CORE_BUILD_OK=1"

# C. Build unions_bench (default SIMD + multi-buffer MTE)
cmake -S {NFS_REPO}/tools/unions_bench -B {TMP_ROOT}/build_bench \
  -DTILEXR_INSTALL_PREFIX={NFS_INSTALL} \
  -DTILEXR_UNIONS_ENABLE_SIMT=OFF \
  -DCMAKE_INSTALL_PREFIX={NFS_INSTALL} > {TMP_ROOT}/build_bench.log 2>&1
cmake --build {TMP_ROOT}/build_bench -j32 >> {TMP_ROOT}/build_bench.log 2>&1
cmake --install {TMP_ROOT}/build_bench >> {TMP_ROOT}/build_bench.log 2>&1
echo "BENCH_BUILD_OK=1"

# D. Quick 2P smoke verify on worker-0 (NPU 0 -> NPU 1) for BOTH MEM and URMA
python3 - <<PY
import sys
sys.path.insert(0, "{NFS_REPO}/tools/unions_bench/scripts")
import gen_traffic_plans as g
for bk, name, shared, q6, q2 in [
    ("MEM_WRITE", "smoke_mem_2p", 0, 0, 0),
    ("URMA_PUT",  "smoke_urma_2p", 1, 16, 8),
]:
    p = g.PlanBuilder(
        name=name, stage="smoke", pattern=name, backend=bk, rank_size=2,
        use_shared_qp=shared, qp_6p=q6, qp_2p=q2, verify_data=1,
        warmup_rounds=2, measured_rounds=10, window_rounds=2,
    )
    if bk == "MEM_WRITE":
        p.add_flow(0, 1, 1024*1024, core_count=4)
    else:
        p.add_flow(0, 1, 4*1024*1024, core_count=4, qp_begin=0, qp_count=4)
    p.write("{TMP_ROOT}/smoke")
PY

LOCAL_IP=$(hostname -I | awk "{{print \$1}}")
export LD_LIBRARY_PATH={NFS_INSTALL}/lib64:{NFS_INSTALL}/lib:/usr/local/Ascend/driver/lib64/driver:${{LD_LIBRARY_PATH:-}}

# Smoke 1: MEM 2P verify
export TILEXR_ENABLE_UDMA=0
export TILEXR_COMM_ID="${{LOCAL_IP}}:12501"
mpirun --allow-run-as-root -np 2 -x LD_LIBRARY_PATH -x TILEXR_ENABLE_UDMA -x TILEXR_COMM_ID -x ASCEND_HOME_PATH \
  {NFS_INSTALL}/bin/tilexr_unions_bench --plan {TMP_ROOT}/smoke/smoke_mem_2p.plan --output-dir {TMP_ROOT}/smoke/mem_out --verify > {TMP_ROOT}/smoke_mem.log 2>&1
echo "SMOKE_MEM_RC=$?"
grep "TILEXR_UNIONS_BENCH " {TMP_ROOT}/smoke_mem.log | head -n 2 || tail -n 15 {TMP_ROOT}/smoke_mem.log

# Smoke 2: URMA 2P verify
export TILEXR_ENABLE_UDMA=1
export TILEXR_UDMA_SHARED_QP_COUNT=24
export TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT=16
export TILEXR_COMM_ID="${{LOCAL_IP}}:12502"
mpirun --allow-run-as-root -np 2 -x LD_LIBRARY_PATH -x TILEXR_ENABLE_UDMA -x TILEXR_UDMA_SHARED_QP_COUNT -x TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT -x TILEXR_COMM_ID -x ASCEND_HOME_PATH \
  {NFS_INSTALL}/bin/tilexr_unions_bench --plan {TMP_ROOT}/smoke/smoke_urma_2p.plan --output-dir {TMP_ROOT}/smoke/urma_out --verify > {TMP_ROOT}/smoke_urma.log 2>&1
echo "SMOKE_URMA_RC=$?"
grep "TILEXR_UNIONS_BENCH " {TMP_ROOT}/smoke_urma.log | head -n 2 || tail -n 15 {TMP_ROOT}/smoke_urma.log
'"""

    rc, so, se = run(ssh_base(key_path) + [build_script], timeout=540)
    # Return bounded clean summary (on failure also fetch tail of failing build log)
    if rc != 0:
        _, log_tail, _ = run(
            ssh_base(key_path) + [
                f"bash -c 'echo ===BUILD_CORE===; tail -n 25 {TMP_ROOT}/build_core.log 2>/dev/null || true; "
                f"echo ===BUILD_BENCH===; tail -n 35 {TMP_ROOT}/build_bench.log 2>/dev/null || true; "
                f"echo ===SMOKE_MEM===; tail -n 20 {TMP_ROOT}/smoke_mem.log 2>/dev/null || true; "
                f"echo ===SMOKE_URMA===; tail -n 20 {TMP_ROOT}/smoke_urma.log 2>/dev/null || true'"
            ],
            timeout=30,
        )
        print(json.dumps({"stage": "build_or_smoke", "rc": rc, "so_tail": so[-1500:], "log_tail": log_tail[-3500:]}, ensure_ascii=False))
        sys.exit(4)

    # Filter out ModelArts banner lines
    lines = [ln for ln in so.splitlines() if ln.startswith(("INFO_JSON=", "CORE_BUILD_OK=", "BENCH_BUILD_OK=", "SMOKE_", "TILEXR_UNIONS_BENCH "))]
    print("\n".join(lines)[:16000])


if __name__ == "__main__":
    main()
