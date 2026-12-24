#!/usr/bin/env python3
"""Probe 8 target workers (worker-0..3 + worker-8..11) on ModelArts job b9db057a (port 31586),
verify 100% idle & 2 supernodes, then run 64P verify+bench+trace sanity A/B across:
  1) e3b3d85 (prior passing Iter 25: 0x00/0x0E/0x2E)
  2) 7fa28f6 (UB/URMA RO->SO->RO 0x01/0x02/0x21/0x22, CQE every Doorbell)
  3) f08ee25 (RO->SO->RO + omit intermediate Doorbell CQEs)"""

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

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as ma  # noqa: E402

JOB_TEXT = r"""
作业ID
b9db057a-c06e-4853-860e-08173a9db68c
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31586
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
worker-0: 10.129.111.86
worker-1: 10.129.111.26
worker-2: 10.129.109.119
worker-3: 10.129.111.34
worker-4: 10.129.104.48
worker-5: 10.129.107.113
worker-6: 10.129.107.81
worker-7: 10.129.110.216
worker-8: 10.129.110.35
worker-9: 10.129.111.111
worker-10: 10.129.108.192
worker-11: 10.129.111.151
worker-12: 10.129.111.95
worker-13: 10.129.107.164
worker-14: 10.129.107.34
worker-15: 10.129.104.41
"""

TARGET_WORKERS = [f"worker-{i}" for i in range(16)]
ENTRY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = 31586
KEY_PAIR = "public_huabei3_fp8"
REPO_URL = "https://github.com/LingquLab/DeepGEMM-Ascend.git"
BRANCH = "codex/megamoe-pooled-dispatch-32core"
REMOTE_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-split32"
BUILD_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/builds/ablation-b9db"
TXR_PREFIX = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr-rx64p"
RUN_ROOT = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/ablation_b9db"
REMOTE_FILES = [
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/config.hpp",
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/transport.hpp",
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/dispatch.hpp",
    "tests/megamoe_pooled/dispatch_multirank_host.cpp",
]

COMMITS = [
    ("e3b3d85", "e3b3d8599aaf632833a424d145b97b3c61230813", 29900, 41),
    ("7fa28f6", "7fa28f6", 29910, 42),
    ("f08ee25", "f08ee25e665736c5f9780367088146bca97c1eeb", 29920, 43),
]

PROBE_PY = r"""
import glob, json, os, subprocess
_, smi = subprocess.run("npu-smi info", shell=True, capture_output=True, text=True, timeout=15).returncode, ""
p = subprocess.run("npu-smi info", shell=True, capture_output=True, text=True, timeout=15)
busy = []
in_p = False
for ln in p.stdout.splitlines():
    if "Process id" in ln:
        in_p = True
        continue
    if in_p:
        s = ln.strip()
        if not s or s.startswith("+") or s.startswith("=") or "No running processes" in s:
            continue
        busy.append(s[:80])
print("__P__" + json.dumps({
    "host": os.uname().nodename,
    "npus": len(glob.glob("/dev/davinci[0-9]*")),
    "idle": len(busy) == 0,
    "busy": busy[:4],
    "sfs_ok": os.path.isdir("/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr-rx64p"),
}))
"""


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def strip_banner(s: str) -> str:
    idx = s.find("entering them in the command line.\n")
    return s[idx + len("entering them in the command line.\n"):] if idx >= 0 else s


def ssh_base_args(node: dict, key_file: Path, ssh_bin: str) -> list[str]:
    proxy_cmd = (
        f'"{ssh_bin}" -i "{key_file}" -p {ENTRY_PORT} '
        f'-o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
        f'-o ConnectTimeout=12 -W %h:%p root@{ENTRY_HOST}'
    )
    return [
        ssh_bin, "-i", str(key_file), "-p", str(node["port"]),
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=12",
        "-o", "LogLevel=ERROR", "-o", f"ProxyCommand={proxy_cmd}",
        f"root@{node['ip']}",
    ]


def ssh_run(node: dict, key_file: Path, ssh_bin: str, cmd: str, timeout: int = 120) -> tuple[int, str, str]:
    try:
        p = subprocess.run(
            [*ssh_base_args(node, key_file, ssh_bin), cmd],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return 124, out, err + "\nTIMEOUT"


def run_bash(node: dict, key_file: Path, ssh_bin: str, sh: str, timeout: int = 180) -> tuple[int, str, str]:
    b = base64.b64encode(sh.encode("utf-8")).decode("ascii")
    cmd = f"python3 -c 'import base64,subprocess,sys; s=base64.b64decode(\"{b}\").decode(); r=subprocess.run([\"bash\",\"-c\",s]); sys.exit(r.returncode)'"
    return ssh_run(node, key_file, ssh_bin, cmd, timeout)


def main() -> int:
    ssh_bin = ma.find_openssh_tool("ssh") or "ssh"
    parsed = ma.parse_job_text(JOB_TEXT)
    key_file = ma.find_private_key(KEY_PAIR, [Path.home() / ".ssh", Path.home(), Path.cwd()])
    if not key_file:
        print(json.dumps({"ok": False, "error": "key_not_found"}))
        return 1

    b_probe = base64.b64encode(PROBE_PY.encode("utf-8")).decode("ascii")
    probe_cmd = f"python3 -c 'import base64; exec(base64.b64decode(\"{b_probe}\").decode())'"
    pres = ma.run_remote(
        parsed=parsed, key_file=key_file,
        port_range=(30000, 30200), fallback_end=31000,
        exec_cmd=probe_cmd, selected_workers=TARGET_WORKERS, timeout=90,
    )
    all_nodes = []
    by_pod: dict[str, list[dict]] = {}
    for w in pres.get("workers", []):
        info = {"name": w["name"], "ip": w.get("ssh_target") or w.get("ip"), "port": w.get("ssh_port"), "ok": w.get("ok")}
        out = w.get("stdout") or ""
        p_idx = out.find("__P__")
        if p_idx >= 0:
            info.update(json.loads(out[p_idx + 5:].splitlines()[0]))
        all_nodes.append(info)
        if info.get("ok") and info.get("idle") and info.get("sfs_ok"):
            host = info.get("host", "")
            pod = host.rsplit("-", 1)[0] if "-" in host else "unknown"
            by_pod.setdefault(pod, []).append(info)

    pods_with_4 = [p for p, lst in sorted(by_pod.items()) if len(lst) >= 4]
    if len(pods_with_4) < 2:
        print(clean_text(json.dumps({
            "ok": False, "stage": "probe",
            "idle_per_pod": {k: [x["name"] for x in v] for k, v in by_pod.items()},
            "all_nodes": [{"name": n["name"], "ip": n["ip"], "port": n["port"], "host": n.get("host"), "idle": n.get("idle"), "busy": n.get("busy", [])[:2]} for n in all_nodes],
        }, ensure_ascii=False, indent=2)))
        return 0

    nodes = []
    for pod in pods_with_4[:2]:
        for item in by_pod[pod][:4]:
            item = dict(item)
            item["node_rank"] = len(nodes)
            nodes.append(item)

    master_ip = nodes[0]["ip"]

    def cleanup():
        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin, "pkill -9 -f dispatch_multirank_host >/dev/null 2>&1 || true", 20), nodes))

    tmp_dir = Path(tempfile.mkdtemp(prefix="dg_b9db_"))
    blobs = {}
    try:
        repo_dir = tmp_dir / "repo"
        subprocess.run(
            ["git", "clone", "--quiet", "--depth", "25", "--branch", BRANCH, REPO_URL, str(repo_dir)],
            check=True, capture_output=True, text=True, timeout=90,
        )
        for tag, ref, _, _ in COMMITS:
            subprocess.run(["git", "-C", str(repo_dir), "checkout", "--quiet", ref], check=True, timeout=30)
            blobs[tag] = {rel: (repo_dir / rel).read_bytes() for rel in REMOTE_FILES}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    runs = []
    try:
        for tag, _, port, dom in COMMITS:
            rec = {"tag": tag}
            base = ssh_base_args(nodes[0], key_file, ssh_bin)
            up_ok = True
            for rel, blob in blobs[tag].items():
                dst = f"{REMOTE_REPO}/{rel}"
                p = subprocess.run([*base, f"cat > '{dst}.tmp' && mv -f '{dst}.tmp' '{dst}'"],
                                   input=blob, capture_output=True, timeout=60)
                if p.returncode != 0:
                    up_ok = False
                    rec["upload_err"] = f"{rel} rc={p.returncode}"
                    break
            if not up_ok:
                runs.append(rec)
                continue

            build_sh = f"""set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
LOCAL_BUILD=/tmp/tilexr/admin/build-b9db
mkdir -p "$LOCAL_BUILD" "{BUILD_DIR}"
cd "{REMOTE_REPO}"
export CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts
bisheng -O2 --npu-arch=dav-3510 --cce-aicore-only \
  -mllvm -enable-hiipu-vf-loop-unroll \
  -mllvm -cce-aicore-dcpreload-args=false \
  -Wno-deprecated-declarations -std=c++20 \
  -Ideep_gemm/include -I"$ASCEND_HOME_PATH/include" \
  -I"$ASCEND_HOME_PATH/aarch64-linux/asc/include/adv_api" \
  -I"{TXR_PREFIX}/include" \
  -c tests/megamoe_pooled/dispatch_snapshot.asc -o "$LOCAL_BUILD/dispatch_snapshot.rel.o"
ld.lld -m aicorelinux -Ttext 0 --no-mmap-output-file \
  "$LOCAL_BUILD/dispatch_snapshot.rel.o" -o "$LOCAL_BUILD/dispatch_snapshot.o"
/usr/bin/g++ -O2 -std=c++20 -pthread \
  -Ideep_gemm/include -I"$ASCEND_HOME_PATH/include" \
  -L"$ASCEND_HOME_PATH/lib64" -Wl,-rpath,"$ASCEND_HOME_PATH/lib64" \
  -Wl,-rpath-link,"$ASCEND_HOME_PATH/lib64" -Wl,--allow-shlib-undefined \
  tests/megamoe_pooled/dispatch_multirank_host.cpp \
  -lascendcl -lhccl -lhcomm -lc_sec -ldl -o "$LOCAL_BUILD/dispatch_multirank_host"
cp "$LOCAL_BUILD/dispatch_snapshot.o" "{BUILD_DIR}/dispatch_snapshot.o.tmp.$$"
mv -f "{BUILD_DIR}/dispatch_snapshot.o.tmp.$$" "{BUILD_DIR}/dispatch_snapshot.o"
cp "$LOCAL_BUILD/dispatch_multirank_host" "{BUILD_DIR}/dispatch_multirank_host.tmp.$$"
mv -f "{BUILD_DIR}/dispatch_multirank_host.tmp.$$" "{BUILD_DIR}/dispatch_multirank_host"
chmod +x "{BUILD_DIR}/dispatch_multirank_host"
"""
            brc, bout, berr = run_bash(nodes[0], key_file, ssh_bin, build_sh, 200)
            rec["build_ok"] = (brc == 0)
            if brc != 0:
                rec["build_err"] = (bout + "\n" + berr)[-400:]
                runs.append(rec)
                continue
            with ThreadPoolExecutor(max_workers=8) as ex:
                list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin, f"ls -la {BUILD_DIR}/dispatch_snapshot.o {BUILD_DIR}/dispatch_multirank_host >/dev/null", 20), nodes))

            cleanup()
            log_dir = f"/tmp/tilexr/admin/logs/sanity_{tag}"
            trace_dir = f"{RUN_ROOT}/sanity_{tag}"

            def launch_one(n):
                nr = n["node_rank"]
                sh = f"""set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export TILEXR_COMM_ID={master_ip}:29600
export TILEXR_ENABLE_IPC=1
export TILEXR_ENABLE_CREDIT_IPC=0
export TILEXR_ENABLE_RDMA=0
export TILEXR_ENABLE_SDMA=0
export LD_LIBRARY_PATH="$ASCEND_HOME_PATH/lib64:{TXR_PREFIX}/lib64:${{LD_LIBRARY_PATH:-}}"
export ASCEND_CACHE_PATH=/tmp/tilexr/admin/jit_cache
export ASCEND_PROCESS_LOG_PATH=/tmp/tilexr/admin/plog
mkdir -p "{log_dir}" "{trace_dir}" /tmp/tilexr/admin/jit_cache /tmp/tilexr/admin/plog
pids=()
for d in 0 1 2 3 4 5 6 7; do
  r=$(( {nr} * 8 + d ))
  "{BUILD_DIR}/dispatch_multirank_host" \
    "{BUILD_DIR}/dispatch_snapshot.o" \
    {master_ip} {port} 64 "$r" "$d" 32 1024 \
    --backend urma --intra-node urma \
    --tilexr-prefix "{TXR_PREFIX}" \
    --tilexr-domain {dom} \
    --split32 1 --send-order out_fm_first --rank-cq 0 \
    --clock-align 1 --clock-align-lead-us 50000 \
    --phase all --t-list 1024 --warmup 10 --iters 20 \
    > "{log_dir}/rank_${{r}}.out" 2> "{log_dir}/rank_${{r}}.err" &
  pids+=($!)
done
fail=0
for i in 0 1 2 3 4 5 6 7; do
  if ! wait "${{pids[$i]}}"; then fail=1; fi
done
if [ "{nr}" -eq 0 ]; then
  cat "{log_dir}/rank_0.out" || true
fi
exit $fail
"""
                return n["name"], run_bash(n, key_file, ssh_bin, sh, 120)

            with ThreadPoolExecutor(max_workers=8) as ex:
                lres = list(ex.map(launch_one, nodes))
            ok_r = all(rc == 0 for _, (rc, _, _) in lres)
            rec["bench_ok"] = ok_r
            r0_out = strip_banner(next((out for name, (_, out, _) in lres if name == nodes[0]["name"]), ""))
            rec["bench"] = [ln.strip() for ln in r0_out.splitlines() if any(k in ln for k in ("[MULTIRANK-", "[DIAG ", "ERROR", "FAIL"))][:6]
            if not ok_r:
                _, eh, _ = ssh_run(
                    nodes[0], key_file, ssh_bin,
                    f'for f in {log_dir}/rank_*.err; do [ -s "$f" ] && echo "=== $f ===" && head -c 1000 "$f" && break; done',
                    20,
                )
                rec["err_head"] = strip_banner(eh)[:1000]
            runs.append(rec)
    finally:
        cleanup()

    print(clean_text(json.dumps({
        "ok": True,
        "nodes": [{"name": n["name"], "ip": n["ip"], "port": n["port"], "host": n.get("host")} for n in nodes],
        "runs": runs,
    }, ensure_ascii=False, indent=2)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
