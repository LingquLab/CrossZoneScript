#!/usr/bin/env python3
"""Clone TileXR at e3629554 on green, upload to new SFS Turbo (08e534e0), build SDK + urma_bench on worker-0, and inspect superpod map."""
import base64, json, os, shutil, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

COMMIT = "e3629554e0dad3d424590c35bdd7cb02a82062b0"
SHORT = COMMIT[:8]
REPO_URL = "https://github.com/LingquLab/TileXR.git"
USER = "d00943142"
REPO_NAME = f"TileXR-dispatch-{SHORT}"
TARGET_WORKERS = ["worker-0", "worker-1", "worker-2", "worker-3", "worker-8", "worker-9", "worker-10", "worker-11"]

HCCL_INSPECT_PY = """
import json, os
info = {}
for p in ("/user/config/jobstart_hccl.json", "/etc/hccl_rootinfo.json"):
    if os.path.isfile(p):
        info[p] = True
if os.path.isfile("/user/config/jobstart_hccl.json"):
    rt = json.load(open("/user/config/jobstart_hccl.json"))
    sp_list = rt.get("super_pod_list") or []
    srv_list = rt.get("server_list") or []
    info["super_pod_cnt"] = len(sp_list)
    info["super_pods"] = [{"sp": x.get("super_pod_id"), "srvs": [s.get("server_id") for s in (x.get("server_list") or [])]} for x in sp_list]
    if not sp_list and srv_list:
        info["server_list"] = [{"srv": s.get("server_id"), "sp": s.get("super_pod_id"), "pod": s.get("pod_id")} for s in srv_list]
    info["top_keys"] = sorted(rt.keys())
print("__BUILD_OK__" + json.dumps(info, ensure_ascii=False))
"""


def prepare_local_repo(cache_dir: Path) -> Path:
    repo_dir = cache_dir / REPO_NAME
    if not (repo_dir / ".git").exists():
        if repo_dir.exists():
            shutil.rmtree(repo_dir)
        repo_dir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", "--depth", "30", "--branch", "codex/dispatch-read-write-bandwidth",
             "--single-branch", REPO_URL, str(repo_dir)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
    else:
        subprocess.run(
            ["git", "-C", str(repo_dir), "fetch", "origin", "codex/dispatch-read-write-bandwidth"],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
    subprocess.run(
        ["git", "-C", str(repo_dir), "checkout", "--force", COMMIT],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    subprocess.run(
        ["git", "-C", str(repo_dir), "submodule", "update", "--init", "--depth", "1",
         "3rdparty/spdlog", "3rdparty/picojson"],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    head = subprocess.check_output(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], text=True).strip()
    if head != COMMIT:
        raise RuntimeError(f"HEAD mismatch: {head} != {COMMIT}")
    return repo_dir


def main():
    t0 = time.monotonic()
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    remote_repo = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/{REPO_NAME}"
    job_name = "ma-job-08e534e0-0b5b-4112-a70a-ceed43014e2c"

    chk = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd=f'test -f "{remote_repo}/tools/urma_coalesce_bench/host/plan.cpp" && echo PRESENT || echo MISSING',
        selected_workers=["worker-0"], timeout=30,
    )
    present = "PRESENT" in ((chk.get("workers") or [{}])[0].get("stdout") or "")
    t_clone, t_up = 0.0, 0.0
    if not present:
        cache_dir = Path.cwd() / "tilexr_cache"
        repo_dir = prepare_local_repo(cache_dir)
        t_clone = round(time.monotonic() - t0, 2)
        up = mw.upload_to_cluster(
            parsed=parsed,
            key_file=key_file,
            port_range=port_range,
            fallback_end=31000,
            src_path=repo_dir,
            dest_path=remote_repo,
            kind="repo",
            workspace_user=USER,
            namespace="tilexr",
            explicit_nfs_mount="/mnt/sfsturbo",
            timeout=300,
        )
        if not up.get("ok"):
            raise RuntimeError(f"upload failed: {up}")
        t_up = round(time.monotonic() - t0, 2)

    local_build = f"/tmp/tilexr/{USER}/{job_name}/build-{SHORT}"
    install_dir = f"{remote_repo}/install"
    bin_dir = f"{remote_repo}/bin"

    build_sh = (
        "set -euo pipefail\n"
        "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
        "export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2\n"
        f"export PYTHONPYCACHEPREFIX=/tmp/tilexr/{USER}/{job_name}/pycache\n"
        f'mkdir -p "{local_build}/sdk" "{local_build}/urma_sgl" "{install_dir}.tmp" "{bin_dir}.tmp"\n'
        f'cd "{remote_repo}"\n'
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
                          "stdout": (w0.get("stdout") or "")[-600:],
                          "stderr": (w0.get("stderr") or "")[-600:],
                          "log_tail": (diag["workers"][0].get("stdout") or "")[-1200:]}, ensure_ascii=False))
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
        "remote_repo": remote_repo,
        "bin_dir": bin_dir,
        "install_dir": install_dir,
        "job_name": job_name,
        "timings_s": {"clone": t_clone, "upload": t_up, "total": round(time.monotonic() - t0, 2)},
        "nfs_refresh_ok": ref.get("all_ok"),
        "hccl_topology": build_info,
    }, ensure_ascii=False))
    if not ref.get("all_ok"):
        sys.exit(1)


if __name__ == "__main__":
    main()
