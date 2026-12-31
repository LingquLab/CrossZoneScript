import concurrent.futures
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import threading
import time

JOB = "ma-job-359c3b01-2e43-43d9-ad9a-e6bc022c6bb6"
USER = "cbh"
SFS_WS = f"/mnt/sfsturbo/tilexr/workspaces/{USER}"
REPO_DIR = f"{SFS_WS}/repos/DeepGEMM-Ascend"
BUILD_DIR = f"{REPO_DIR}/.build/pooled_full5"
RUNNER = f"{REPO_DIR}/tests/megamoe_pooled/run_full5_distributed.py"
TMP_ROOT = f"/tmp/tilexr/{USER}/{JOB}"
SDK_LIB = "/mnt/sfsturbo/tilexr/workspaces/hapi-hzy/installs/tilexr-sdk/lib64"

W_PACE_GBPS = int(os.environ.get("MA_W_PACE_GBPS", "20"))
GMM_OPT = int(os.environ.get("MA_GMM_OPT", "1039913443"))
W_PACE_FLAGS = int(os.environ.get("MA_W_PACE_FLAGS", "1393"))
MASTER_PORT = int(os.environ.get("MA_MASTER_PORT", "29712"))


def worker_host(i: int) -> str:
    return f"{JOB}-worker-{i}.{JOB}"


def run_on_worker(i: int, sh_cmd: str, timeout: int = 240):
    if i == 0:
        p = subprocess.run(["bash", "-c", sh_cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout)
    else:
        p = subprocess.run(
            [
                "ssh", "-p", "2222", "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                "-o", "ConnectTimeout=8", f"root@{worker_host(i)}",
                "bash -c " + shlex.quote(sh_cmd),
            ],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout,
        )
    return p.returncode, p.stdout


def main():
    selected = [int(x) for x in sys.argv[1].split(",")]
    master_ip = sys.argv[2]
    assert len(selected) == 4 and master_ip

    stop_hb = threading.Event()
    def hb():
        while not stop_hb.wait(15):
            print("HB", flush=True)
    threading.Thread(target=hb, daemon=True).start()

    w0 = selected[0]
    cst = timezone(timedelta(hours=8))
    ts = datetime.now(cst).strftime("%Y%m%d_%H%M")
    run_name = f"{ts}_ep32_L12_f1_gsw1d_noring_flags{W_PACE_FLAGS}_gbps{W_PACE_GBPS}_profile"
    local_log_base = f"{TMP_ROOT}/runtime_logs/{run_name}"
    sfs_run_dir = f"{SFS_WS}/runs/{run_name}"

    base_cmd = [
        "python3", RUNNER,
        "--nnodes", "4", "--local-ranks", "8",
        "--master-addr", master_ip, "--master-port", str(MASTER_PORT),
        "--build-dir", BUILD_DIR,
        "--tokens", "1024", "--local-experts", "12", "--topk", "6",
        "--shared", "1", "--hidden", "5120", "--intermediate", "2304",
        "--ng", "32", "--nw", "16", "--nd", "16", "--ns", "16", "--nc", "16",
        "--cold-l2", "1", "--verify", "1", "--warmup", "3", "--iterations", "13",
        "--profile", "1", "--gmm-opt", str(GMM_OPT),
        "--w-pace-flags", str(W_PACE_FLAGS), "--w-pace-gbps", str(W_PACE_GBPS),
        "--timeout", "180",
    ]

    def launch_rank(nr: int):
        wi = selected[nr]
        cmd = base_cmd + ["--node-rank", str(nr), "--log-dir", local_log_base]
        sh_cmd = (
            f"ls {BUILD_DIR} >/dev/null 2>&1 || true; "
            f"mkdir -p {local_log_base} {TMP_ROOT}/pycache {TMP_ROOT}/jit_cache; "
            f"export PYTHONDONTWRITEBYTECODE=1; "
            f"export PYTHONPYCACHEPREFIX={TMP_ROOT}/pycache; "
            f"export ASCEND_CACHE_PATH={TMP_ROOT}/jit_cache; "
            f"export LD_LIBRARY_PATH={SDK_LIB}:/usr/local/Ascend/cann/lib64:/usr/local/Ascend/cann/runtime/lib64:${{LD_LIBRARY_PATH:-}}; "
            + " ".join(shlex.quote(x) for x in cmd)
        )
        rc, out = run_on_worker(wi, sh_cmd, timeout=240)
        return {"nr": nr, "w": wi, "rc": rc, "out_tail": out[-800:]}

    t_run = time.time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        node_results = list(ex.map(launch_rank, range(4)))
    run_s = round(time.time() - t_run, 2)
    all_ok = all(r["rc"] == 0 for r in node_results)

    archive_cmd = (
        f"set -euo pipefail; mkdir -p {sfs_run_dir}; "
        f"RDIR=$(ls -dt {local_log_base}/full5-node0-* 2>/dev/null | head -n 1); "
        f"test -n \"$RDIR\"; "
        f"cp -f \"$RDIR/result.json\" {sfs_run_dir}/result.json; "
        f"cp -f \"$RDIR/rank_0.log\" {sfs_run_dir}/rank_0.log; "
        f"cp -f \"$RDIR/profile/profile_cluster_summary.json\" {sfs_run_dir}/profile_cluster_summary.json; "
        f"cp -f \"$RDIR/profile/chrome_trace_rank0_rank0.json\" {sfs_run_dir}/chrome_trace_rank0_rank0.json; "
        f"echo ARCHIVE_OK"
    )
    arch_rc, arch_out = run_on_worker(w0, archive_cmd, timeout=30)

    subprocess.run(["bash", "-c", f"ls {sfs_run_dir} >/dev/null 2>&1 || true"])
    sfs_p = Path(sfs_run_dir)
    res_json = {}
    verify_lines = []
    prof_summary = {}
    files_info = {}
    if arch_rc == 0 and (sfs_p / "result.json").is_file():
        res_json = json.loads((sfs_p / "result.json").read_text("utf-8", "replace"))
        r0_txt = (sfs_p / "rank_0.log").read_text("utf-8", "replace")
        for ln in r0_txt.splitlines():
            if any(k in ln for k in ("FULL5_VERIFY", "FULL5_BENCH", "FULL5_CONFIG", "global_max_abs", "FAIL", "ERROR")):
                verify_lines.append(ln.strip())
        ps = json.loads((sfs_p / "profile_cluster_summary.json").read_text("utf-8", "replace"))
        for k in ("config", "cluster_summary", "cluster", "summary", "pools", "gmm", "weights", "dispatch", "combine"):
            if k in ps:
                prof_summary[k] = ps[k]
        if not prof_summary:
            prof_summary = {k: ps[k] for k in list(ps.keys())[:10]}
        for fn in ("result.json", "rank_0.log", "profile_cluster_summary.json", "chrome_trace_rank0_rank0.json"):
            fp = sfs_p / fn
            if fp.is_file():
                files_info[fn] = fp.stat().st_size

    stop_hb.set()
    print(
        json.dumps(
            {
                "status": "RAN",
                "all_ok": all_ok,
                "run_s": run_s,
                "selected_workers": selected,
                "master_ip": master_ip,
                "run_name": run_name,
                "sfs_run_dir": sfs_run_dir,
                "arch_rc": arch_rc,
                "arch_tail": arch_out[-300:],
                "files": files_info,
                "node_rcs": [(r["w"], r["rc"]) for r in node_results],
                "node_tails": [] if all_ok else node_results,
                "result_summary": res_json.get("summary", {}),
                "verify_lines": verify_lines[:15],
                "prof_keys": list(prof_summary.keys()),
                "prof_snippet": json.dumps(prof_summary, ensure_ascii=False)[:4000],
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
