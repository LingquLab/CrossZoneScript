#!/usr/bin/env python3
"""Update dispatch.hpp on SFS Turbo, rebuild dispatch_snapshot.o, poll 5s for idle/train.py,
run 64P out_fm_first_rcq0 (T=1024, warmup=10, iters=20) + T=1024 PhaseTrace, and keepalive train.py."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as ma  # noqa: E402
import run_bench_64p as rb  # noqa: E402
import capture_best_trace_1024 as ct  # noqa: E402

REPO_URL = "https://github.com/LingquLab/DeepGEMM-Ascend.git"
BRANCH = "codex/megamoe-pooled-dispatch-32core"
REMOTE_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-split32"
REMOTE_FILES = [
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/config.hpp",
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/transport.hpp",
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/dispatch.hpp",
    "tests/megamoe_pooled/dispatch_multirank_host.cpp",
]
OUT_SUBDIR = "out_fm_first_rcq0_static_compact"


def update_dispatch_hpp_and_rebuild(key_file: Path, ssh_bin: str) -> dict:
    tmp_dir = Path(tempfile.mkdtemp(prefix="dg_faststart_"))
    file_blobs = {}
    try:
        repo_dir = tmp_dir / "repo"
        subprocess.run(
            ["git", "clone", "--quiet", "--depth", "1", "--branch", BRANCH, REPO_URL, str(repo_dir)],
            check=True, capture_output=True, text=True, timeout=90,
        )
        head = subprocess.check_output(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], text=True).strip()
        for rel in REMOTE_FILES:
            file_blobs[rel] = (repo_dir / rel).read_bytes()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    proxy_cmd = (
        f'"{ssh_bin}" -i "{key_file}" -p {rb.ENTRY["port"]} '
        f'-o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
        f'-o ConnectTimeout=12 -W %h:%p {rb.ENTRY["user"]}@{rb.ENTRY["host"]}'
    )
    node0 = rb.NODES[0]
    ssh_base = [
        ssh_bin, "-i", str(key_file), "-p", str(node0["port"]),
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ConnectTimeout=12", "-o", "LogLevel=ERROR",
        "-o", f"ProxyCommand={proxy_cmd}",
        f"root@{node0['ip']}",
    ]
    for rel, blob in file_blobs.items():
        dst = f"{REMOTE_REPO}/{rel}"
        put_cmd = f"cat > '{dst}.tmp' && mv -f '{dst}.tmp' '{dst}'"
        p = subprocess.run([*ssh_base, put_cmd], input=blob, capture_output=True, timeout=60)
        if p.returncode != 0:
            return {"ok": False, "stage": f"upload:{rel}", "rc": p.returncode, "err": p.stderr.decode("utf-8", "replace")[-400:]}

    build_sh = f"""set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
LOCAL_BUILD=/tmp/tilexr/admin/build-split32
mkdir -p "$LOCAL_BUILD" "{rb.BUILD_DIR}"
cd "{REMOTE_REPO}"
export CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts
bisheng -O2 --npu-arch=dav-3510 --cce-aicore-only \
  -mllvm -enable-hiipu-vf-loop-unroll \
  -mllvm -cce-aicore-dcpreload-args=false \
  -Wno-deprecated-declarations -std=c++20 \
  -Ideep_gemm/include -I"$ASCEND_HOME_PATH/include" \
  -I"$ASCEND_HOME_PATH/aarch64-linux/asc/include/adv_api" \
  -I"{rb.TXR_PREFIX}/include" \
  -c tests/megamoe_pooled/dispatch_snapshot.asc -o "$LOCAL_BUILD/dispatch_snapshot.rel.o"
ld.lld -m aicorelinux -Ttext 0 --no-mmap-output-file \
  "$LOCAL_BUILD/dispatch_snapshot.rel.o" -o "$LOCAL_BUILD/dispatch_snapshot.o"
/usr/bin/g++ -O2 -std=c++20 -pthread \
  -Ideep_gemm/include -I"$ASCEND_HOME_PATH/include" \
  -L"$ASCEND_HOME_PATH/lib64" -Wl,-rpath,"$ASCEND_HOME_PATH/lib64" \
  -Wl,-rpath-link,"$ASCEND_HOME_PATH/lib64" -Wl,--allow-shlib-undefined \
  tests/megamoe_pooled/dispatch_multirank_host.cpp \
  -lascendcl -lhccl -lhcomm -lc_sec -ldl -o "$LOCAL_BUILD/dispatch_multirank_host"
cp "$LOCAL_BUILD/dispatch_snapshot.o" "{rb.BUILD_DIR}/dispatch_snapshot.o.tmp.$$"
mv -f "{rb.BUILD_DIR}/dispatch_snapshot.o.tmp.$$" "{rb.BUILD_DIR}/dispatch_snapshot.o"
cp "$LOCAL_BUILD/dispatch_multirank_host" "{rb.BUILD_DIR}/dispatch_multirank_host.tmp.$$"
mv -f "{rb.BUILD_DIR}/dispatch_multirank_host.tmp.$$" "{rb.BUILD_DIR}/dispatch_multirank_host"
chmod +x "{rb.BUILD_DIR}/dispatch_multirank_host"
ls -la "{rb.BUILD_DIR}/dispatch_snapshot.o" "{rb.BUILD_DIR}/dispatch_multirank_host"
echo BOTH_REBUILD_OK
"""
    b = base64.b64encode(build_sh.encode("utf-8")).decode("ascii")
    rc, out, err = rb.ssh_run_node(
        node0, key_file, ssh_bin,
        f"python3 -c 'import base64,subprocess,sys; s=base64.b64decode(\"{b}\").decode(); r=subprocess.run([\"bash\",\"-c\",s]); sys.exit(r.returncode)'",
        240,
    )
    if rc == 0:
        with ThreadPoolExecutor(max_workers=len(rb.NODES)) as ex:
            list(ex.map(lambda n: rb.ssh_run_node(n, key_file, ssh_bin, f"ls -la {rb.BUILD_DIR}/dispatch_snapshot.o {rb.BUILD_DIR}/dispatch_multirank_host >/dev/null", 20), rb.NODES))
    return {"ok": rc == 0, "commit": head, "rc": rc, "tail": (out + "\n" + err)[-500:]}


def main() -> int:
    ssh_bin = ma.find_openssh_tool("ssh") or "ssh"
    key_file = ma.find_private_key(rb.KEY_PAIR, [Path.home() / ".ssh", Path.home(), Path.cwd()])

    build_info = update_dispatch_hpp_and_rebuild(key_file, ssh_bin)
    if not build_info.get("ok"):
        print(rb.clean_text(json.dumps({"status": "BUILD_FAILED", "build": build_info}, ensure_ascii=False, indent=2)))
        return 0

    poll_info = rb.poll_until_idle(key_file, ssh_bin, max_wait_s=600)
    if not poll_info.get("ready"):
        print(rb.clean_text(json.dumps({"status": "POLL_TIMEOUT", "build": build_info, "poll": poll_info}, ensure_ascii=False, indent=2)))
        return 0

    bench_case = {"name": OUT_SUBDIR, "order": "out_fm_first", "rcq": 0, "tcp_port": 29870, "domain": 47}
    trace_case = {"name": OUT_SUBDIR, "order": "out_fm_first", "rcq": 0, "tcp_port": 29880, "domain": 48}
    bench_ok = False
    bench_lines = []
    trace_ok = False
    trace_lines = []
    deep = None
    try:
        with ThreadPoolExecutor(max_workers=len(rb.NODES)) as ex:
            res = list(ex.map(lambda n: (n["name"], rb.ssh_run_node(n, key_file, ssh_bin, rb.make_node_launch_cmd(n, bench_case), 180)), rb.NODES))
        bench_ok = all(rc == 0 for _, (rc, _, _) in res)
        r0 = next((out for name, (_, out, _) in res if name == "worker-0"), "")
        bench_lines = [ln.strip() for ln in r0.splitlines() if any(k in ln for k in ("[MULTIRANK-VERIFY]", "[MULTIRANK-BENCH]", "[DIAG ", "ERROR", "FAIL"))]

        if bench_ok:
            with ThreadPoolExecutor(max_workers=len(rb.NODES)) as ex:
                tres = list(ex.map(lambda n: (n["name"], rb.ssh_run_node(n, key_file, ssh_bin, ct.make_trace_cmd(n, trace_case), 180)), rb.NODES))
            trace_ok = all(rc == 0 for _, (rc, _, _) in tres)
            tr0 = next((out for name, (_, out, _) in tres if name == "worker-0"), "")
            trace_lines = [
                ln.strip() for ln in tr0.splitlines()
                if any(k in ln for k in ("[MULTIRANK-", "[DISPATCH-TRACE]", "TTFB(us):", "FusedRoute", "SendDoorbell", "RecvXReady", "PoolBarrier", "DEndPublish", "RecvPlan", "RecvExpert", "RouteReady"))
            ]
            if trace_ok:
                deep = ct.deep_analyze_trace(key_file, ssh_bin, f"{rb.RUN_ROOT}/{OUT_SUBDIR}/T1024_rank0000_trace.json")
    finally:
        rb.cleanup_stragglers(key_file, ssh_bin)
        keepalive = rb.restart_train_keepalive(key_file, ssh_bin)

    out = {
        "status": "DONE",
        "build": build_info,
        "poll": poll_info,
        "bench_ok": bench_ok,
        "bench_lines": bench_lines[:12],
        "trace_ok": trace_ok,
        "trace_lines": trace_lines[:24],
        "deep_trace": deep,
        "keepalive_train": keepalive,
    }
    print(rb.clean_text(json.dumps(out, ensure_ascii=False, indent=2)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
