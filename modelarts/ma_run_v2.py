#!/usr/bin/env python3
"""Direct ModelArts worker-0/worker-1 driver for clos_p2p_mix_bench v2 (port 2222 ProxyCommand)."""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

ENTRY = "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = "31266"
JOB_SVC = "ma-job-b70ab04f-c1ea-4304-a4cf-035bbb13a7dc"
W0_HOST = f"{JOB_SVC}-worker-0.{JOB_SVC}"
W1_HOST = f"{JOB_SVC}-worker-1.{JOB_SVC}"
W0_IP = "12.16.6.105"

TILEXR_ROOT = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-e3629554"
TILEXR_INSTALL = f"{TILEXR_ROOT}/install"
BENCH_REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/clos_p2p_mix_bench_v2"
RUN_ROOT = "/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/20261230_clos_p2p_v2"
LOCAL_TMP = "/tmp/tilexr/d00943142/clos_p2p_v2"


def clean(val):
    if isinstance(val, str):
        return CTRL_RE.sub("", val.replace("\r\n", "\n").replace("\r", "\n"))
    if isinstance(val, list):
        return [clean(x) for x in val]
    if isinstance(val, dict):
        return {k: clean(v) for k, v in val.items()}
    return val


def get_key() -> str:
    p = Path.home() / ".ssh" / "public_huabei3_fp8.pem"
    if not p.is_file():
        raise RuntimeError(f"missing key: {p}")
    return str(p)


def ssh_worker(host: str, cmd: str, key: str, timeout: int = 120, stdin_bytes: bytes | None = None) -> dict:
    proxy = (
        f'ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
        f'-i "{key}" -p {ENTRY_PORT} -W %h:%p {ENTRY}'
    )
    argv = [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", f"ProxyCommand={proxy}", "-i", key, "-p", "2222",
        f"root@{host}", cmd,
    ]
    p = subprocess.run(argv, input=stdin_bytes, capture_output=True, timeout=timeout)
    out = p.stdout.decode("utf-8", errors="replace") if isinstance(p.stdout, bytes) else (p.stdout or "")
    err = p.stderr.decode("utf-8", errors="replace") if isinstance(p.stderr, bytes) else (p.stderr or "")
    return {"rc": p.returncode, "stdout": out, "stderr": err}


def pack_dir_targz(src_dir: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for p in sorted(src_dir.rglob("*")):
            if "__pycache__" in p.parts or "results" in p.parts:
                continue
            tf.add(p, arcname=str(p.relative_to(src_dir)))
    return buf.getvalue()


def action_upload_and_build(args: dict, key: str) -> dict:
    src = SCRIPT_DIR.parent / "bench" / "clos_p2p_mix_bench"
    if not src.is_dir():
        raise RuntimeError(f"missing bench dir: {src}")
    blob = pack_dir_targz(src)
    # Stream tar into staging dir on SFS Turbo and atomically swap
    stage = f"{BENCH_REPO}.stage.{int(time.time())}"
    upload_cmd = (
        f"set -e; mkdir -p '{stage}'; tar -xzf - -C '{stage}'; "
        f"rm -rf '{BENCH_REPO}.old'; "
        f"if [ -d '{BENCH_REPO}' ]; then mv '{BENCH_REPO}' '{BENCH_REPO}.old'; fi; "
        f"mv '{stage}' '{BENCH_REPO}'; rm -rf '{BENCH_REPO}.old'; ls -la '{BENCH_REPO}'"
    )
    up = ssh_worker(W0_HOST, upload_cmd, key, timeout=60, stdin_bytes=blob)
    if up["rc"] != 0:
        return {"ok": False, "stage": "upload", "rc": up["rc"], "err": up["stderr"][-800:], "out": up["stdout"][-800:]}

    build_cmd = f"""set -e
source /usr/local/Ascend/ascend-toolkit/set_env.sh
rm -rf '{LOCAL_TMP}/build_bench'
mkdir -p '{LOCAL_TMP}/build_bench' '{BENCH_REPO}/bin'
cmake -S '{BENCH_REPO}' -B '{LOCAL_TMP}/build_bench' \
  -DASCEND_HOME_PATH="$ASCEND_HOME_PATH" \
  -DTILEXR_ROOT='{TILEXR_ROOT}' \
  -DTILEXR_INSTALL='{TILEXR_INSTALL}'
cmake --build '{LOCAL_TMP}/build_bench' -j"$(nproc)"
cp -f '{LOCAL_TMP}/build_bench/clos_p2p_mix_bench' '{BENCH_REPO}/bin/clos_p2p_mix_bench.tmp'
cp -f '{LOCAL_TMP}/build_bench/clos_p2p_mix_kernel.o' '{BENCH_REPO}/bin/clos_p2p_mix_kernel.o.tmp'
mv -f '{BENCH_REPO}/bin/clos_p2p_mix_bench.tmp' '{BENCH_REPO}/bin/clos_p2p_mix_bench'
mv -f '{BENCH_REPO}/bin/clos_p2p_mix_kernel.o.tmp' '{BENCH_REPO}/bin/clos_p2p_mix_kernel.o'
ls -lh '{BENCH_REPO}/bin/clos_p2p_mix_bench' '{BENCH_REPO}/bin/clos_p2p_mix_kernel.o'
"""
    bd = ssh_worker(W0_HOST, build_cmd, key, timeout=180)
    if bd["rc"] != 0:
        return {"ok": False, "stage": "build", "rc": bd["rc"], "err": bd["stderr"][-1200:], "out": bd["stdout"][-1200:]}

    # Refresh NFS cache on worker-1
    rf = ssh_worker(W1_HOST, f"ls -lh '{BENCH_REPO}/bin/clos_p2p_mix_bench' '{BENCH_REPO}/bin/clos_p2p_mix_kernel.o'", key, timeout=30)
    if rf["rc"] != 0:
        return {"ok": False, "stage": "nfs_refresh", "rc": rf["rc"], "err": rf["stderr"][-600:]}

    # Run smoke test if requested
    if args.get("run_smoke", True):
        sm = action_run_manifest({
            "run_name": "smoke_v2",
            "cases": "cases_smoke.tsv",
            "comm_port": 29710,
            "batch": int(args.get("batch", 64)),
            "split": args.get("split", "contiguous"),
            "warmup": 5,
            "samples": 10,
            "clock_lead_ms": 20,
            "timeout": 120,
        }, key)
        return {"ok": sm["ok"], "stage": "smoke", "build_tail": bd["stdout"][-400:], "smoke": sm}

    return {"ok": True, "stage": "built", "build_tail": bd["stdout"][-600:]}


def action_run_manifest(args: dict, key: str) -> dict:
    run_name = args["run_name"]
    cases_file = args["cases"]
    comm_port = int(args.get("comm_port", 29720))
    batch = int(args.get("batch", 64))
    split = args.get("split", "contiguous")
    warmup = int(args.get("warmup", 5))
    samples = int(args.get("samples", 10))
    clock_lead_ms = int(args.get("clock_lead_ms", 20))
    timeout = int(args.get("timeout", 600))
    six = int(args.get("six", 16))
    two = int(args.get("two", 8))
    mem_cores = int(args.get("mem_cores", 32))

    # Optional inline custom cases text
    if args.get("cases_text"):
        cpath = f"{BENCH_REPO}/{cases_file}"
        w = ssh_worker(W0_HOST, f"cat > '{cpath}'", key, timeout=30, stdin_bytes=args["cases_text"].encode("utf-8"))
        if w["rc"] != 0:
            return {"ok": False, "stage": "write_cases", "err": w["stderr"][-400:]}
        ssh_worker(W1_HOST, f"ls -l '{cpath}' >/dev/null", key, timeout=20)

    def node_cmd(idx: int) -> str:
        log_dir = f"{RUN_ROOT}/{run_name}/node{idx}"
        eid_rootinfo = f"{LOCAL_TMP}/hccl_rootinfo_eid.json"
        filter_py = (
            "import json; d=json.load(open('/etc/hccl_rootinfo.json')); "
            "def f(o):\n"
            " if isinstance(o,dict):\n"
            "  if isinstance(o.get('rank_addr_list'),list): o['rank_addr_list']=[x for x in o['rank_addr_list'] if not(isinstance(x,dict) and x.get('addr_type') and x.get('addr_type')!='EID')]\n"
            "  for v in o.values(): f(v)\n"
            " elif isinstance(o,list):\n"
            "  for x in o: f(x)\n"
            f"f(d); json.dump(d, open('{eid_rootinfo}','w'))"
        )
        return (
            f"set -e; "
            f"source /usr/local/Ascend/ascend-toolkit/set_env.sh; "
            f"export LD_LIBRARY_PATH='{TILEXR_INSTALL}/lib64:{TILEXR_INSTALL}/lib':$LD_LIBRARY_PATH; "
            f"export PYTHONPYCACHEPREFIX='{LOCAL_TMP}/pycache'; "
            f"export ASCEND_SLOG_PRINT_TO_STDOUT=0; "
            f"export ASCEND_PROCESS_LOG_PATH='{LOCAL_TMP}/plog_{run_name}_n{idx}'; "
            f"mkdir -p '{log_dir}' '{LOCAL_TMP}/pycache' '{LOCAL_TMP}/plog_{run_name}_n{idx}'; "
            f"python3 -c \"{filter_py}\"; "
            f"export TILEXR_UDMA_ROOTINFO_PATH='{eid_rootinfo}'; "
            f"python3 '{BENCH_REPO}/run_2node.py' "
            f"--binary '{BENCH_REPO}/bin/clos_p2p_mix_bench' "
            f"--elf '{BENCH_REPO}/bin/clos_p2p_mix_kernel.o' "
            f"--cases '{BENCH_REPO}/{cases_file}' "
            f"--log-dir '{log_dir}' "
            f"--node-index {idx} "
            f"--comm-ip '{W0_IP}' --comm-port {comm_port} "
            f"--devices 0,1,2,3,4,5,6,7 "
            f"--six {six} --two {two} --mem-cores {mem_cores} "
            f"--batch {batch} --split '{split}' "
            f"--warmup {warmup} --samples {samples} --clock-lead-ms {clock_lead_ms} "
            f"--timeout {timeout}"
        )

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=2) as ex:
        f0 = ex.submit(ssh_worker, W0_HOST, node_cmd(0), key, timeout + 40)
        f1 = ex.submit(ssh_worker, W1_HOST, node_cmd(1), key, timeout + 40)
        r0 = f0.result()
        r1 = f1.result()
    elapsed = round(time.time() - t0, 1)

    if r0["rc"] != 0 or r1["rc"] != 0:
        diag = ssh_worker(
            W0_HOST,
            f"tail -n 25 '{RUN_ROOT}/{run_name}/node0/rank0.log' 2>&1 || true",
            key, timeout=20
        )
        return {
            "ok": False, "run_name": run_name, "elapsed_s": elapsed,
            "rc0": r0["rc"], "rc1": r1["rc"],
            "err0": r0["stderr"][-500:], "err1": r1["stderr"][-500:],
            "rank0_tail": diag["stdout"][-1200:],
        }

    # Summarize on worker-0
    sum_cmd = (
        f"set -e; "
        f"export PYTHONPYCACHEPREFIX='{LOCAL_TMP}/pycache'; "
        f"python3 '{BENCH_REPO}/sweep.py' summarize "
        f"--logs '{RUN_ROOT}/{run_name}/node0/rank0.log' "
        f"--output-dir '{RUN_ROOT}/{run_name}/summary_acl' --metric acl_bw_gbps; "
        f"python3 '{BENCH_REPO}/sweep.py' summarize "
        f"--logs '{RUN_ROOT}/{run_name}/node0/rank0.log' "
        f"--output-dir '{RUN_ROOT}/{run_name}/summary_kern' --metric kernel_bw_gbps; "
        f"grep -c '^BENCH_RESULT ' '{RUN_ROOT}/{run_name}/node0/rank0.log'; "
        f"tail -n 2 '{RUN_ROOT}/{run_name}/node0/rank0.log'"
    )
    sm = ssh_worker(W0_HOST, sum_cmd, key, timeout=30)
    return {
        "ok": sm["rc"] == 0,
        "run_name": run_name,
        "elapsed_s": elapsed,
        "summary_dir": f"{RUN_ROOT}/{run_name}/summary_acl",
        "out": sm["stdout"][-1600:],
    }


def action_read_file(args: dict, key: str) -> dict:
    path = args["path"]
    start = int(args.get("start_line", 1))
    end = int(args.get("end_line", 120))
    res = ssh_worker(W0_HOST, f"sed -n '{start},{end}p' '{path}'; echo '---TOTAL_LINES---'; wc -l < '{path}'", key, timeout=20)
    return {"ok": res["rc"] == 0, "path": path, "start": start, "end": end, "text": res["stdout"][-3200:]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    cli = ap.parse_args()
    args = json.loads(Path(cli.args_file).read_text(encoding="utf-8"))
    key = get_key()
    action = args["action"]
    if action == "upload_and_build":
        res = action_upload_and_build(args, key)
    elif action == "run_manifest":
        res = action_run_manifest(args, key)
    elif action == "read_file":
        res = action_read_file(args, key)
    else:
        raise RuntimeError(f"unknown action: {action}")
    print(json.dumps(clean(res), ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps(clean({"ok": False, "error": f"{type(exc).__name__}: {exc}"}), ensure_ascii=False))
        raise SystemExit(1)
