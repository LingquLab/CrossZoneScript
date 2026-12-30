#!/usr/bin/env python3
"""8-node 64-rank ModelArts driver for clos_scale_mix_bench (worker-0..7 via port 2222 ProxyCommand)."""

from __future__ import annotations

import argparse
import io
import json
import re
import subprocess
import tarfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

ENTRY = "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = "31266"
JOB_SVC = "ma-job-b70ab04f-c1ea-4304-a4cf-035bbb13a7dc"
W0_IP = "12.16.6.105"

TILEXR_ROOT = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-e3629554"
TILEXR_INSTALL = f"{TILEXR_ROOT}/install"
BENCH_REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/clos_scale_mix_bench"
RUN_ROOT = "/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/20261230_clos_scale"
LOCAL_TMP = "/tmp/tilexr/d00943142/clos_scale"


def worker_host(idx: int) -> str:
    return f"{JOB_SVC}-worker-{idx}.{JOB_SVC}"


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


def ssh_worker(idx: int, cmd: str, key: str, timeout: int = 180, stdin_bytes: bytes | None = None) -> dict:
    host = worker_host(idx)
    proxy = (
        f'ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
        f'-i "{key}" -p {ENTRY_PORT} -W %h:%p {ENTRY}'
    )
    argv = [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", f"ProxyCommand={proxy}", "-i", key, "-p", "2222",
        f"root@{host}", cmd,
    ]
    p = subprocess.run(argv, input=stdin_bytes, capture_output=True, timeout=timeout)
    out = p.stdout.decode("utf-8", errors="replace") if isinstance(p.stdout, bytes) else (p.stdout or "")
    err = p.stderr.decode("utf-8", errors="replace") if isinstance(p.stderr, bytes) else (p.stderr or "")
    return {"node": idx, "rc": p.returncode, "stdout": out, "stderr": err}


def pack_dir_targz(src_dir: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for p in sorted(src_dir.rglob("*")):
            if "__pycache__" in p.parts or "results" in p.parts:
                continue
            tf.add(p, arcname=str(p.relative_to(src_dir)))
    return buf.getvalue()


def prep_all_workers(num_nodes: int, key: str) -> list[dict]:
    eid_path = f"{LOCAL_TMP}/hccl_rootinfo_eid.json"
    filter_py = (
        "import json, pathlib; "
        f"pathlib.Path('{LOCAL_TMP}').mkdir(parents=True, exist_ok=True); "
        "d = json.load(open('/etc/hccl_rootinfo.json')); "
        "f = lambda o: ([o.__setitem__('rank_addr_list', [x for x in o['rank_addr_list'] if not (isinstance(x, dict) and x.get('addr_type') and x.get('addr_type') != 'EID')]) if isinstance(o.get('rank_addr_list'), list) else None, [f(v) for v in o.values()]] if isinstance(o, dict) else ([f(x) for x in o] if isinstance(o, list) else None)); "
        f"f(d); json.dump(d, open('{eid_path}', 'w'))"
    )
    cmd = (
        f"set -e; mkdir -p '{LOCAL_TMP}/pycache'; "
        f"python3 -c \"{filter_py}\"; "
        f"ls -lh '{BENCH_REPO}/bin/clos_scale_mix_bench' '{BENCH_REPO}/bin/clos_scale_mix_kernel.o' '{eid_path}' >/dev/null; "
        f"echo OK"
    )
    with ThreadPoolExecutor(max_workers=num_nodes) as ex:
        futs = [ex.submit(ssh_worker, i, cmd, key, 45) for i in range(num_nodes)]
        return [f.result() for f in futs]


def action_upload_and_build(args: dict, key: str) -> dict:
    num_nodes = int(args.get("num_nodes", 8))
    src = SCRIPT_DIR.parent / "bench" / "clos_scale_mix_bench"
    if not src.is_dir():
        raise RuntimeError(f"missing bench dir: {src}")
    blob = pack_dir_targz(src)
    stage = f"{BENCH_REPO}.stage.{int(time.time())}"
    upload_cmd = (
        f"set -e; mkdir -p '{stage}'; tar -xzf - -C '{stage}'; "
        f"rm -rf '{BENCH_REPO}.old'; "
        f"if [ -d '{BENCH_REPO}' ]; then mv '{BENCH_REPO}' '{BENCH_REPO}.old'; fi; "
        f"mv '{stage}' '{BENCH_REPO}'; rm -rf '{BENCH_REPO}.old'; ls -la '{BENCH_REPO}'"
    )
    up = ssh_worker(0, upload_cmd, key, timeout=60, stdin_bytes=blob)
    if up["rc"] != 0:
        return {"ok": False, "stage": "upload", "rc": up["rc"], "err": up["stderr"][-800:]}

    build_cmd = f"""set -e
source /usr/local/Ascend/ascend-toolkit/set_env.sh
rm -rf '{LOCAL_TMP}/build'
mkdir -p '{LOCAL_TMP}/build' '{BENCH_REPO}/bin'
cmake -S '{BENCH_REPO}' -B '{LOCAL_TMP}/build' \
  -DASCEND_HOME_PATH="$ASCEND_HOME_PATH" \
  -DTILEXR_ROOT='{TILEXR_ROOT}' \
  -DTILEXR_INSTALL='{TILEXR_INSTALL}'
cmake --build '{LOCAL_TMP}/build' -j"$(nproc)"
cp -f '{LOCAL_TMP}/build/clos_scale_mix_bench' '{BENCH_REPO}/bin/clos_scale_mix_bench.tmp'
cp -f '{LOCAL_TMP}/build/clos_scale_mix_kernel.o' '{BENCH_REPO}/bin/clos_scale_mix_kernel.o.tmp'
mv -f '{BENCH_REPO}/bin/clos_scale_mix_bench.tmp' '{BENCH_REPO}/bin/clos_scale_mix_bench'
mv -f '{BENCH_REPO}/bin/clos_scale_mix_kernel.o.tmp' '{BENCH_REPO}/bin/clos_scale_mix_kernel.o'
ls -lh '{BENCH_REPO}/bin/clos_scale_mix_bench' '{BENCH_REPO}/bin/clos_scale_mix_kernel.o'
"""
    bd = ssh_worker(0, build_cmd, key, timeout=180)
    if bd["rc"] != 0:
        return {"ok": False, "stage": "build", "rc": bd["rc"], "err": bd["stderr"][-1200:], "out": bd["stdout"][-1200:]}

    prep = prep_all_workers(num_nodes, key)
    bad_prep = [{"node": r["node"], "rc": r["rc"], "err": r["stderr"][-300:]} for r in prep if r["rc"] != 0]
    if bad_prep:
        return {"ok": False, "stage": "prep_workers", "bad": bad_prep}

    if args.get("run_smoke", True):
        sm = action_run_manifest({
            "run_name": "smoke_64r",
            "cases": "cases_smoke.tsv",
            "num_nodes": num_nodes,
            "comm_port": 29810,
            "warmup": 5,
            "samples": 5,
            "clock_lead_ms": 35,
            "timeout": 180,
        }, key)
        return {"ok": sm["ok"], "stage": "smoke", "smoke": sm}

    return {"ok": True, "stage": "built", "workers_prepped": num_nodes}


def action_run_manifest(args: dict, key: str) -> dict:
    run_name = args["run_name"]
    cases_file = args["cases"]
    num_nodes = int(args.get("num_nodes", 8))
    comm_port = int(args.get("comm_port", 29820))
    six = int(args.get("six", 16))
    two = int(args.get("two", 8))
    mem_cores = int(args.get("mem_cores", 32))
    batch = int(args.get("batch", 64))
    warmup = int(args.get("warmup", 5))
    samples = int(args.get("samples", 7))
    clock_lead_ms = int(args.get("clock_lead_ms", 35))
    timeout = int(args.get("timeout", 600))

    if args.get("prep_workers", False):
        prep = prep_all_workers(num_nodes, key)
        bad_prep = [r["node"] for r in prep if r["rc"] != 0]
        if bad_prep:
            return {"ok": False, "stage": "prep_workers", "bad_nodes": bad_prep}

    def node_cmd(idx: int) -> str:
        log_dir = f"{RUN_ROOT}/{run_name}/node{idx}"
        return (
            f"set -e; "
            f"source /usr/local/Ascend/ascend-toolkit/set_env.sh; "
            f"export LD_LIBRARY_PATH='{TILEXR_INSTALL}/lib64:{TILEXR_INSTALL}/lib':$LD_LIBRARY_PATH; "
            f"export PYTHONPYCACHEPREFIX='{LOCAL_TMP}/pycache'; "
            f"export ASCEND_SLOG_PRINT_TO_STDOUT=0; "
            f"export ASCEND_PROCESS_LOG_PATH='{LOCAL_TMP}/plog_{run_name}_n{idx}'; "
            f"export TILEXR_UDMA_ROOTINFO_PATH='{LOCAL_TMP}/hccl_rootinfo_eid.json'; "
            f"mkdir -p '{log_dir}' '{LOCAL_TMP}/pycache' '{LOCAL_TMP}/plog_{run_name}_n{idx}'; "
            f"python3 '{BENCH_REPO}/run_multinode.py' "
            f"--binary '{BENCH_REPO}/bin/clos_scale_mix_bench' "
            f"--elf '{BENCH_REPO}/bin/clos_scale_mix_kernel.o' "
            f"--cases '{BENCH_REPO}/{cases_file}' "
            f"--log-dir '{log_dir}' "
            f"--node-index {idx} --num-nodes {num_nodes} "
            f"--comm-ip '{W0_IP}' --comm-port {comm_port} "
            f"--devices 0,1,2,3,4,5,6,7 "
            f"--six {six} --two {two} --mem-cores {mem_cores} --batch {batch} "
            f"--warmup {warmup} --samples {samples} --clock-lead-ms {clock_lead_ms} "
            f"--timeout {timeout}"
        )

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=num_nodes) as ex:
        futs = [ex.submit(ssh_worker, i, node_cmd(i), key, timeout + 45) for i in range(num_nodes)]
        res = [f.result() for f in futs]
    elapsed = round(time.time() - t0, 1)

    bad = [{"node": r["node"], "rc": r["rc"], "err": r["stderr"][-300:]} for r in res if r["rc"] != 0]
    if bad:
        diag = ssh_worker(0, f"tail -n 25 '{RUN_ROOT}/{run_name}/node0/rank0.log' 2>&1 || true", key, 25)
        return {
            "ok": False, "run_name": run_name, "elapsed_s": elapsed,
            "bad": bad[:4], "rank0_tail": diag["stdout"][-1500:],
        }

    sum_cmd = (
        f"set -e; export PYTHONPYCACHEPREFIX='{LOCAL_TMP}/pycache'; "
        f"python3 '{BENCH_REPO}/sweep.py' summarize "
        f"--logs '{RUN_ROOT}/{run_name}/node0/rank0.log' "
        f"--output-dir '{RUN_ROOT}/{run_name}/summary'; "
        f"echo '===SUM==='; cat '{RUN_ROOT}/{run_name}/summary/summary.txt'"
    )
    sm = ssh_worker(0, sum_cmd, key, timeout=45)
    out = sm["stdout"]
    idx = out.find("===SUM===")
    summary_text = out[idx + len("===SUM==="):].strip() if idx >= 0 else out[-3500:]
    return {
        "ok": sm["rc"] == 0,
        "run_name": run_name,
        "elapsed_s": elapsed,
        "summary_text": summary_text,
    }


def action_diag(args: dict, key: str) -> dict:
    run_name = args["run_name"]
    node = int(args.get("node", 0))
    rank = int(args.get("rank", node * 8))
    lines = int(args.get("lines", 35))
    cmd = f"echo '===LOG==='; tail -n {lines} '{RUN_ROOT}/{run_name}/node{node}/rank{rank}.log' 2>&1 || true"
    r = ssh_worker(0, cmd, key, 25)
    out = r["stdout"]
    i = out.find("===LOG===")
    return {"ok": True, "text": out[i:] if i >= 0 else out[-2500:]}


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
    elif action == "diag":
        res = action_diag(args, key)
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
