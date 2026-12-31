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

JOB = "ma-job-438bc214-cfc9-4924-9c12-4203719058b2"
USER = "cbh"
SFS_WS = f"/mnt/sfsturbo/tilexr/workspaces/{USER}"
REPO_DIR = f"{SFS_WS}/repos/DeepGEMM-Ascend"
RUNNER = f"{REPO_DIR}/tests/megamoe_pooled/run_full5_distributed.py"
TMP_ROOT = f"/tmp/tilexr/{USER}/{JOB}"
SDK_LIB = "/mnt/sfsturbo/tilexr/workspaces/hapi-hzy/installs/tilexr-sdk/lib64"
PROBE_PATH = f"{SFS_WS}/probe_node.py"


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
                "-o", "ConnectTimeout=6", f"root@{worker_host(i)}",
                "bash -c " + shlex.quote(sh_cmd),
            ],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout,
        )
    return p.returncode, p.stdout


def main():
    build_subdir = sys.argv[1]
    gmm_opt = int(sys.argv[2])
    w_pace_flags = int(sys.argv[3])
    w_pace_gbps = int(sys.argv[4])
    split32 = int(sys.argv[5])
    tag_suffix = sys.argv[6]
    master_port = int(sys.argv[7])
    build_dir = f"{REPO_DIR}/.build/{build_subdir}"

    stop_hb = threading.Event()
    def hb():
        while not stop_hb.wait(15):
            print("HB", flush=True)
    threading.Thread(target=hb, daemon=True).start()

    # Probe all 16 workers and pick 4 idle from SP0 (0..7) + 4 idle from SP1 (8..15)
    def check_one(wi):
        try:
            rc, out = run_on_worker(wi, f"ls {build_dir} >/dev/null 2>&1 || true; python3 {PROBE_PATH}", timeout=15)
            data = None
            for ln in reversed(out.splitlines()):
                if ln.strip().startswith("{"):
                    try:
                        data = json.loads(ln.strip())
                        break
                    except Exception:
                        pass
            return {"w": wi, "rc": rc, "data": data}
        except Exception as e:
            return {"w": wi, "rc": -1, "data": None, "err": str(e)[-80:]}

    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        checks = list(ex.map(check_one, range(16)))

    sp0_idle = [c for c in checks[:8] if c["rc"] == 0 and c["data"] and c["data"].get("procs", 1) == 0]
    sp1_idle = [c for c in checks[8:] if c["rc"] == 0 and c["data"] and c["data"].get("procs", 1) == 0]
    if len(sp0_idle) < 4 or len(sp1_idle) < 4:
        stop_hb.set()
        print(json.dumps({
            "status": "NOT_ENOUGH_IDLE",
            "sp0_idle": [c["w"] for c in sp0_idle],
            "sp1_idle": [c["w"] for c in sp1_idle],
        }, ensure_ascii=False), flush=True)
        return

    chosen_objs = sp0_idle[:4] + sp1_idle[:4]
    selected = [c["w"] for c in chosen_objs]
    w0 = selected[0]
    master_ip = chosen_objs[0]["data"]["ip"]
    assert master_ip, f"missing master_ip for worker-{w0}"

    cst = timezone(timedelta(hours=8))
    ts = datetime.now(cst).strftime("%Y%m%d_%H%M")
    run_name = f"{ts}_ep64_L6_f1_{tag_suffix}_profile"
    local_log_base = f"{TMP_ROOT}/runtime_logs/{run_name}"
    sfs_run_dir = f"{SFS_WS}/runs/{run_name}"

    base_cmd = [
        "python3", RUNNER,
        "--nnodes", "8", "--local-ranks", "8",
        "--master-addr", master_ip, "--master-port", str(master_port),
        "--build-dir", build_dir,
        "--tokens", "1024", "--local-experts", "6", "--topk", "6",
        "--shared", "1", "--hidden", "5120", "--intermediate", "2304",
        "--ng", "32", "--nw", "16", "--ns", "16",
        "--cold-l2", "1", "--verify", "0", "--warmup", "3", "--iterations", "13",
        "--profile", "1", "--gmm-opt", str(gmm_opt),
        "--w-pace-flags", str(w_pace_flags), "--w-pace-gbps", str(w_pace_gbps),
        "--timeout", "180",
    ]
    if split32:
        base_cmd += ["--split32", "1", "--nd", "32", "--nc", "0"]
    else:
        base_cmd += ["--nd", "16", "--nc", "16"]

    def launch_rank(nr: int):
        wi = selected[nr]
        cmd = base_cmd + ["--node-rank", str(nr), "--log-dir", local_log_base]
        sh_cmd = (
            f"ls {build_dir} >/dev/null 2>&1 || true; "
            f"mkdir -p {local_log_base} {TMP_ROOT}/pycache {TMP_ROOT}/jit_cache; "
            f"export PYTHONDONTWRITEBYTECODE=1; "
            f"export PYTHONPYCACHEPREFIX={TMP_ROOT}/pycache; "
            f"export ASCEND_CACHE_PATH={TMP_ROOT}/jit_cache; "
            f"export LD_LIBRARY_PATH={SDK_LIB}:/usr/local/Ascend/cann/lib64:/usr/local/Ascend/cann/runtime/lib64:${{LD_LIBRARY_PATH:-}}; "
            + " ".join(shlex.quote(x) for x in cmd)
        )
        rc, out = run_on_worker(wi, sh_cmd, timeout=240)
        return {"nr": nr, "w": wi, "rc": rc, "out_tail": out[-700:]}

    t_run = time.time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        node_results = list(ex.map(launch_rank, range(8)))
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
    key_lines = []
    cluster_stats = {}
    files_info = {}
    if arch_rc == 0 and (sfs_p / "result.json").is_file():
        res_json = json.loads((sfs_p / "result.json").read_text("utf-8", "replace"))
        r0_txt = (sfs_p / "rank_0.log").read_text("utf-8", "replace")
        for ln in r0_txt.splitlines():
            if any(k in ln for k in ("FULL5_CONFIG", "FULL5_BENCH", "Cluster mean", "Slowest rank", "Fastest rank", "Pool ", "FAIL", "ERROR")):
                key_lines.append(ln.strip())
        ps = json.loads((sfs_p / "profile_cluster_summary.json").read_text("utf-8", "replace"))
        ranks = ps.get("ranks", [])
        if ranks:
            def avg(k):
                vals = [r[k] for r in ranks if k in r]
                return round(sum(vals) / len(vals), 2) if vals else None
            def mx(k):
                vals = [r[k] for r in ranks if k in r]
                return round(max(vals), 2) if vals else None
            cluster_stats = {
                "world": len(ranks),
                "total_wall_mean": avg("total_wall_us"), "total_wall_max": mx("total_wall_us"),
                "d_end_mean": avg("d_end_us"), "d_end_max": mx("d_end_us"),
                "w_end_mean": avg("w_end_us"), "w_expand_mean": avg("w_expand_mean_us"),
                "w_wait_wfree_mean": avg("w_wait_wfree_us"),
                "g_end_mean": avg("g_end_us"), "g_end_max": mx("g_end_us"),
                "g_busy_mean": avg("g_busy_mean_us"), "g_aic_util_mean": avg("g_aic_util_pct"),
                "g_first_tile_mean": avg("g_first_tile_us"), "g_first_gmm2_mean": avg("g_first_gmm2_us"),
                "s_end_mean": avg("s_end_us"), "s_active_mean": avg("s_active_mean_us"),
                "r0": ranks[0],
            }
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
                "key_lines": key_lines[:25],
                "cluster_stats": cluster_stats,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
