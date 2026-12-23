#!/usr/bin/env python3
"""Build TileXR SDK + urma_bench on worker-0 (CPU-only) from already-uploaded SFS Turbo repo, refresh NFS on target workers, and inspect HCCL superpod map."""
import base64, json, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

COMMIT = "47073edb97fa908f9b5d4d4bd66916bc122d0b61"
SHORT = COMMIT[:8]
USER = "d00943142"
JOB_NAME = "ma-job-4f641ec7-305a-4eee-9f78-2b663351d044"
REPO_NAME = f"TileXR-dispatch-{SHORT}"
REMOTE_REPO = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/{REPO_NAME}"
TARGET_WORKERS = ["worker-0", "worker-1", "worker-2", "worker-3", "worker-8", "worker-9", "worker-10", "worker-11"]

HCCL_INSPECT_PY = """
import json
rt = json.load(open("/user/config/jobstart_hccl.json"))
rl = rt.get("rank_list") or []
by_srv = {}
for item in rl:
    srv = item.get("server_id") or item.get("host_ip") or item.get("container_ip")
    if srv not in by_srv:
        by_srv[srv] = {k: item.get(k) for k in ("server_id", "super_pod_id", "pod_id", "server_ip", "host_ip", "device_ip", "super_device_id", "rank_id") if k in item}
print("__BUILD_OK__" + json.dumps({"rank_count": len(rl), "sample_keys": sorted(rl[0].keys()) if rl else [], "servers": by_srv}, ensure_ascii=False))
"""

def main():
    t0 = time.monotonic()
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")

    local_build = f"/tmp/tilexr/{USER}/{JOB_NAME}/build-{SHORT}"
    install_dir = f"{REMOTE_REPO}/install"
    bin_dir = f"{REMOTE_REPO}/bin"

    build_sh = (
        "set -euo pipefail\n"
        "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
        "export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2\n"
        f"export PYTHONPYCACHEPREFIX=/tmp/tilexr/{USER}/{JOB_NAME}/pycache\n"
        f'test -f "{REMOTE_REPO}/tools/urma_coalesce_bench/host/plan.cpp"\n'
        f'mkdir -p "{local_build}/sdk" "{local_build}/urma_sgl" "{install_dir}.tmp" "{bin_dir}.tmp"\n'
        f'cd "{REMOTE_REPO}"\n'
        f'cmake -S . -B "{local_build}/sdk" '
        f'-DCMAKE_INSTALL_PREFIX="{install_dir}.tmp" '
        '-DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DBUILD_TESTING=OFF '
        '-DTILEXR_BUILD_DIAGNOSTICS=ON -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950 '
        f'> "{local_build}/cmake_sdk.log" 2>&1\n'
        f'cmake --build "{local_build}/sdk" -j32 >> "{local_build}/cmake_sdk.log" 2>&1\n'
        f'cmake --install "{local_build}/sdk" >> "{local_build}/cmake_sdk.log" 2>&1\n'
        f'rm -rf "{install_dir}" && mv "{install_dir}.tmp" "{install_dir}"\n'
        f'export TILEXR_INSTALL="{install_dir}"\n'
        f'cmake -S tools/urma_coalesce_bench -B "{local_build}/urma_sgl" '
        '-DASCEND_HOME_PATH="$ASCEND_HOME_PATH" -DTILEXR_INSTALL="$TILEXR_INSTALL" '
        f'> "{local_build}/cmake_bench.log" 2>&1\n'
        f'cmake --build "{local_build}/urma_sgl" --target urma_bench -j16 >> "{local_build}/cmake_bench.log" 2>&1\n'
        f'cp "{local_build}/urma_sgl/urma_bench" "{bin_dir}.tmp/urma_bench"\n'
        f'cp "{local_build}/urma_sgl/urma_coalesce_kernel.o" "{bin_dir}.tmp/urma_coalesce_kernel.o"\n'
        f'rm -rf "{bin_dir}" && mv "{bin_dir}.tmp" "{bin_dir}"\n'
        'export LD_LIBRARY_PATH="$TILEXR_INSTALL/lib:$TILEXR_INSTALL/lib64:${LD_LIBRARY_PATH:-}"\n'
        f'MISSING=$(ldd "{bin_dir}/urma_bench" | grep "not found" || true)\n'
        'if [ -n "$MISSING" ]; then echo "MISSING_LIBS=$MISSING" >&2; exit 1; fi\n'
        "python3 - <<'ENDPY'\n"
        + HCCL_INSPECT_PY.strip() + "\n"
        "ENDPY\n"
    )
    b64 = base64.b64encode(build_sh.encode("utf-8")).decode("ascii")
    res = mw.run_remote(
        parsed=parsed,
        key_file=key_file,
        port_range=port_range,
        fallback_end=31000,
        exec_cmd=f"echo '{b64}' | base64 -d | bash",
        selected_workers=["worker-0"],
        timeout=420,
    )
    w0 = res["workers"][0]
    if not w0.get("ok"):
        diag = mw.run_remote(
            parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
            exec_cmd=f"tail -n 30 '{local_build}/cmake_sdk.log' '{local_build}/cmake_bench.log' 2>/dev/null || true",
            selected_workers=["worker-0"], timeout=30,
        )
        print(json.dumps({"ok": False, "build_rc": w0.get("exit_code"),
                          "stdout": (w0.get("stdout") or "")[-800:],
                          "stderr": (w0.get("stderr") or "")[-800:],
                          "log_tail": (diag["workers"][0].get("stdout") or "")[-2000:]}, ensure_ascii=False))
        sys.exit(1)

    build_info = None
    for line in (w0.get("stdout") or "").splitlines():
        if "__BUILD_OK__" in line:
            build_info = json.loads(line.split("__BUILD_OK__", 1)[1])

    ref = mw.run_remote(
        parsed=parsed,
        key_file=key_file,
        port_range=port_range,
        fallback_end=31000,
        exec_cmd=f"ls -la '{bin_dir}/urma_bench' '{bin_dir}/urma_coalesce_kernel.o' '{install_dir}/lib' >/dev/null && echo OK",
        selected_workers=TARGET_WORKERS,
        timeout=60,
    )
    print(json.dumps({
        "ok": bool(ref.get("all_ok")),
        "commit": COMMIT,
        "remote_repo": REMOTE_REPO,
        "bin_dir": bin_dir,
        "install_dir": install_dir,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "nfs_refresh_ok": ref.get("all_ok"),
        "hccl_topology": build_info,
    }, ensure_ascii=False))
    if not ref.get("all_ok"):
        sys.exit(1)

if __name__ == "__main__":
    main()
