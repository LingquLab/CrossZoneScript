#!/usr/bin/env python3
"""Run 64P (32+32p across hcccm worker-0..3 + cc2cn worker-8..11) Split32 Dispatch ablation sweep
on ModelArts job 5acee339 (entry port 30360), covering:
  v0_base_f08ee25 : baseline f08ee25 (RO->SO->RO + omit intermediate CQE, old pairing & RX_MULT=2)
  v1_pair_rx1     : HEAD 7d7c974 default (balanced 6p+2p/6p+FM pairing + early TX helper RX_MULT=1)
  v2_defer_e0     : HEAD + DG_SPLIT32_DEFER_E0_READY=1 (e0 pure data ignition + e0/e1 shared SO)
  v3_wqe1_inter   : HEAD + DG_SPLIT32_WQE_MODE=1 (2-token/4-SGE [X0,SF0,X1,SF1] + strided MTE3)
  v4_wqe2_mtesfm  : HEAD + DG_SPLIT32_WQE_MODE=2 (MTE2->UB->MTE3 packed 1-BB [SF+Meta] + 2-SGE X)
  v5_wqe3_1sge    : HEAD + DG_SPLIT32_WQE_MODE=3 (MTE2->UB->MTE3 packed 1-BB [SF+Meta] + 1-SGE X)
  v6_defer_e0_m2  : HEAD + DG_SPLIT32_DEFER_E0_READY=2 (also defer e2..L-2 to Phase 0 tail)
Also backs up prior Iter 25 trace (e3b3d85) to green Desktop without overwriting it."""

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

ENTRY = {
    "user": "root",
    "host": "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com",
    "port": 30360,
}
KEY_PAIR = "public_huabei3_fp8"

NODES = [
    {"name": "worker-0",  "ip": "10.129.109.130", "port": 30000, "node_rank": 0},
    {"name": "worker-1",  "ip": "10.129.108.166", "port": 30001, "node_rank": 1},
    {"name": "worker-2",  "ip": "10.129.106.122", "port": 30008, "node_rank": 2},
    {"name": "worker-3",  "ip": "10.129.109.41",  "port": 30009, "node_rank": 3},
    {"name": "worker-8",  "ip": "10.129.105.49",  "port": 30015, "node_rank": 4},
    {"name": "worker-9",  "ip": "10.129.104.218", "port": 30017, "node_rank": 5},
    {"name": "worker-10", "ip": "10.129.110.103", "port": 30002, "node_rank": 6},
    {"name": "worker-11", "ip": "10.129.108.117", "port": 30003, "node_rank": 7},
]
MASTER_IP = "10.129.109.130"

REPO_URL = "https://github.com/LingquLab/DeepGEMM-Ascend.git"
BRANCH = "codex/megamoe-pooled-dispatch-32core"
BASE_COMMIT = "f08ee25e665736c5f9780367088146bca97c1eeb"
HEAD_COMMIT = "7d7c974"

REMOTE_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-split32"
BUILD_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/builds/ablation-5acee"
TXR_PREFIX = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr-rx64p"
RUN_ROOT = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/ablation_5acee"
PRIOR_TRACE = (
    "/mnt/sfsturbo/tilexr/workspaces/admin/runs/split32_64p_0c6e6b5/"
    "out_fm_first_rcq0_static_compact/T1024_rank0000_trace.json"
)
REMOTE_FILES = [
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/config.hpp",
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/transport.hpp",
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/dispatch.hpp",
    "tests/megamoe_pooled/dispatch_multirank_host.cpp",
]

VARIANTS = [
    {"name": "v0_base_f08ee25", "ref": BASE_COMMIT, "defs": "",                                 "port": 29900, "dom": 41},
    {"name": "v1_pair_rx1",     "ref": "HEAD",      "defs": "",                                 "port": 29910, "dom": 42},
    {"name": "v2_defer_e0",     "ref": "HEAD",      "defs": "-DDG_SPLIT32_DEFER_E0_READY=1",    "port": 29920, "dom": 43},
    {"name": "v3_wqe1_inter",   "ref": "HEAD",      "defs": "-DDG_SPLIT32_WQE_MODE=1",          "port": 29930, "dom": 44},
    {"name": "v4_wqe2_mtesfm",  "ref": "HEAD",      "defs": "-DDG_SPLIT32_WQE_MODE=2",          "port": 29940, "dom": 45},
    {"name": "v5_wqe3_1sge",    "ref": "HEAD",      "defs": "-DDG_SPLIT32_WQE_MODE=3",          "port": 29950, "dom": 46},
    {"name": "v6_defer_e0_m2",  "ref": "HEAD",      "defs": "-DDG_SPLIT32_DEFER_E0_READY=2",    "port": 29960, "dom": 47},
]


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def ssh_base_args(node: dict, key_file: Path, ssh_bin: str) -> list[str]:
    proxy_cmd = (
        f'"{ssh_bin}" -i "{key_file}" -p {ENTRY["port"]} '
        f'-o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
        f'-o ConnectTimeout=12 -W %h:%p {ENTRY["user"]}@{ENTRY["host"]}'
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


def cleanup_stragglers(key_file: Path, ssh_bin: str) -> None:
    cmd = "pkill -9 -f dispatch_multirank_host >/dev/null 2>&1 || true"
    with ThreadPoolExecutor(max_workers=len(NODES)) as ex:
        list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin, cmd, 20), NODES))


def upload_files(key_file: Path, ssh_bin: str, blobs: dict[str, bytes]) -> tuple[bool, str]:
    base = ssh_base_args(NODES[0], key_file, ssh_bin)
    for rel, blob in blobs.items():
        dst = f"{REMOTE_REPO}/{rel}"
        p = subprocess.run([*base, f"cat > '{dst}.tmp' && mv -f '{dst}.tmp' '{dst}'"],
                           input=blob, capture_output=True, timeout=60)
        if p.returncode != 0:
            return False, f"upload {rel} rc={p.returncode}: {p.stderr.decode('utf-8','replace')[-200:]}"
    return True, "ok"


def build_variant(key_file: Path, ssh_bin: str, defs: str) -> tuple[bool, str]:
    sh = f"""set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
LOCAL_BUILD=/tmp/tilexr/admin/build-ablation
mkdir -p "$LOCAL_BUILD" "{BUILD_DIR}"
cd "{REMOTE_REPO}"
export CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts
bisheng -O2 --npu-arch=dav-3510 --cce-aicore-only \
  -mllvm -enable-hiipu-vf-loop-unroll \
  -mllvm -cce-aicore-dcpreload-args=false \
  -Wno-deprecated-declarations -std=c++20 {defs} \
  -Ideep_gemm/include -I"$ASCEND_HOME_PATH/include" \
  -I"$ASCEND_HOME_PATH/aarch64-linux/asc/include/adv_api" \
  -I"{TXR_PREFIX}/include" \
  -c tests/megamoe_pooled/dispatch_snapshot.asc -o "$LOCAL_BUILD/dispatch_snapshot.rel.o"
ld.lld -m aicorelinux -Ttext 0 --no-mmap-output-file \
  "$LOCAL_BUILD/dispatch_snapshot.rel.o" -o "$LOCAL_BUILD/dispatch_snapshot.o"
/usr/bin/g++ -O2 -std=c++20 -pthread {defs} \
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
    rc, out, err = run_bash(NODES[0], key_file, ssh_bin, sh, 200)
    if rc == 0:
        with ThreadPoolExecutor(max_workers=len(NODES)) as ex:
            list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin,
                                          f"ls -la {BUILD_DIR}/dispatch_snapshot.o {BUILD_DIR}/dispatch_multirank_host >/dev/null", 20), NODES))
        return True, "ok"
    return False, (out + "\n" + err)[-400:]


def launch_phase(key_file: Path, ssh_bin: str, vname: str, phase: str, tcp_port: int, domain: int) -> tuple[bool, list[str]]:
    trace_dir = f"{RUN_ROOT}/{vname}"
    log_dir = f"/tmp/tilexr/admin/logs/{vname}_{phase}"

    def one(node: dict):
        nr = node["node_rank"]
        extra = "--warmup 10 --iters 20" if phase == "all" else f'--trace-dir "{trace_dir}"'
        sh = f"""set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export TILEXR_COMM_ID={MASTER_IP}:29600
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
    {MASTER_IP} {tcp_port} 64 "$r" "$d" 32 1024 \
    --backend urma --intra-node urma \
    --tilexr-prefix "{TXR_PREFIX}" \
    --tilexr-domain {domain} \
    --split32 1 --send-order out_fm_first --rank-cq 0 \
    --clock-align 1 --clock-align-lead-us 50000 \
    --phase {phase} --t-list 1024 {extra} \
    > "{log_dir}/rank_${{r}}.out" 2> "{log_dir}/rank_${{r}}.err" &
  pids+=($!)
done
fail=0
for i in 0 1 2 3 4 5 6 7; do
  if ! wait "${{pids[$i]}}"; then fail=1; fi
done
if [ "{nr}" -eq 0 ]; then
  cat "{log_dir}/rank_0.out" || true
  [ "$fail" -ne 0 ] && tail -n 20 "{log_dir}/rank_0.err" || true
fi
exit $fail
"""
        return node["name"], run_bash(node, key_file, ssh_bin, sh, 150)

    with ThreadPoolExecutor(max_workers=len(NODES)) as ex:
        res = list(ex.map(one, NODES))
    ok = all(rc == 0 for _, (rc, _, _) in res)
    r0 = next((out for name, (_, out, _) in res if name == "worker-0"), "")
    keys = ("[MULTIRANK-", "[DISPATCH-TRACE]", "TTFB(us):", "FusedRoute", "SendDoorbell",
            "RecvPlanEmit", "RecvXReady", "RecvExpert", "DEndPublish", "[DIAG ", "FAIL", "ERROR")
    lines = [ln.strip() for ln in r0.splitlines() if any(k in ln for k in keys)]
    if not ok:
        for name, (rc, out, err) in res:
            if rc != 0:
                lines.append(f"FAIL {name} rc={rc} tail={(out + ' ' + err)[-180:].strip()}")
                break
    return ok, lines[:20]


def summarize_trace_w0(key_file: Path, ssh_bin: str, trace_path: str) -> dict:
    py = f"""
import json, pathlib
p = pathlib.Path({trace_path!r})
if not p.is_file():
    print("__T__" + json.dumps({{"ok": False}}))
else:
    data = json.loads(p.read_text(encoding="utf-8"))
    evs = [e for e in data.get("traceEvents", []) if e.get("ph") in ("X", "i", "I")]
    st = {{}}
    xr = []
    db_by_w = {{}}
    for e in evs:
        nm = e.get("name", "")
        ts, dur = float(e.get("ts", 0.0)), float(e.get("dur", 0.0))
        d = st.setdefault(nm, [0, 1e18, 0.0, 0.0])
        d[0] += 1
        if ts < d[1]: d[1] = ts
        if ts + dur > d[2]: d[2] = ts + dur
        d[3] += dur
        if nm == "RecvXReadyPub":
            xr.append((ts, e.get("args", {{}}).get("task", -1)))
        elif nm == "SendDoorbell":
            w = e.get("tid", -1)
            db_by_w[w] = max(db_by_w.get(w, 0.0), ts + dur)
    xr.sort()
    summary = {{
        k: {{"cnt": v[0], "first": round(v[1], 2), "end": round(v[2], 2), "mean": round(v[3] / v[0], 2)}}
        for k, v in st.items() if k in ("FusedRouteMetaCount", "SendDoorbell", "RecvPlanEmit", "RecvHelpCopy", "RecvXReadyPub", "RecvExpertPlanPub", "DEndPublish")
    }}
    out = {{
        "ok": True,
        "b0_xr": round(xr[0][0], 2) if len(xr) > 0 else 0.0,
        "b1_xr": round(xr[1][0], 2) if len(xr) > 1 else 0.0,
        "b2_xr": round(xr[2][0], 2) if len(xr) > 2 else 0.0,
        "last_xr": round(xr[-1][0], 2) if xr else 0.0,
        "tx_min_end": round(min(db_by_w.values()), 2) if db_by_w else 0.0,
        "tx_max_end": round(max(db_by_w.values()), 2) if db_by_w else 0.0,
        "stats": summary,
    }}
    print("__T__" + json.dumps(out))
"""
    b = base64.b64encode(py.encode("utf-8")).decode("ascii")
    rc, out, _ = ssh_run(NODES[0], key_file, ssh_bin,
                         f"python3 -c 'import base64; exec(base64.b64decode(\"{b}\").decode())'", 30)
    idx = out.find("__T__")
    if rc == 0 and idx >= 0:
        return json.loads(out[idx + 5:].splitlines()[0])
    return {"ok": False, "rc": rc}


def backup_prior_trace(key_file: Path, ssh_bin: str) -> dict:
    # Backup Iter 25 trace to SFS Turbo ablation folder + green Desktop
    run_bash(NODES[0], key_file, ssh_bin,
             f'mkdir -p "{RUN_ROOT}"; [ -f "{PRIOR_TRACE}" ] && cp -f "{PRIOR_TRACE}" "{RUN_ROOT}/T1024_rank0000_trace_e3b3d85.json" || true', 20)
    p = subprocess.run([*ssh_base_args(NODES[0], key_file, ssh_bin), f"cat {PRIOR_TRACE}"],
                       capture_output=True, timeout=30)
    if p.returncode == 0 and p.stdout:
        out_dir = Path.home() / "Desktop" if (Path.home() / "Desktop").exists() else Path.home()
        dst = out_dir / "T1024_rank0000_trace_e3b3d85.json"
        dst.write_bytes(p.stdout)
        return {"ok": True, "bytes": len(p.stdout), "green_path": str(dst)}
    return {"ok": False, "rc": p.returncode}


def main() -> int:
    ssh_bin = ma.find_openssh_tool("ssh") or "ssh"
    key_file = ma.find_private_key(KEY_PAIR, [Path.home() / ".ssh", Path.home(), Path.cwd()])
    if not key_file:
        print(json.dumps({"ok": False, "error": "key_not_found"}))
        return 1

    backup_info = backup_prior_trace(key_file, ssh_bin)

    # Clone branch once on green with depth=15 so both BASE_COMMIT (f08ee25) and HEAD (7d7c974) exist.
    tmp_dir = Path(tempfile.mkdtemp(prefix="dg_ablation_"))
    blobs_by_ref: dict[str, dict[str, bytes]] = {}
    head_sha = ""
    try:
        repo_dir = tmp_dir / "repo"
        subprocess.run(
            ["git", "clone", "--quiet", "--depth", "15", "--branch", BRANCH, REPO_URL, str(repo_dir)],
            check=True, capture_output=True, text=True, timeout=90,
        )
        head_sha = subprocess.check_output(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], text=True).strip()
        for key, target in ((BASE_COMMIT, BASE_COMMIT), ("HEAD", head_sha)):
            subprocess.run(["git", "-C", str(repo_dir), "checkout", "--quiet", target], check=True, timeout=30)
            blobs_by_ref[key] = {rel: (repo_dir / rel).read_bytes() for rel in REMOTE_FILES}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    results = []
    loaded_ref = None
    try:
        for v in VARIANTS:
            entry = {"name": v["name"], "defs": v["defs"], "ref": v["ref"][:7]}
            if v["ref"] != loaded_ref:
                ok_up, msg_up = upload_files(key_file, ssh_bin, blobs_by_ref[v["ref"]])
                if not ok_up:
                    entry["error"] = msg_up
                    results.append(entry)
                    continue
                loaded_ref = v["ref"]

            ok_b, msg_b = build_variant(key_file, ssh_bin, v["defs"])
            if not ok_b:
                entry["build_ok"] = False
                entry["build_err"] = msg_b
                results.append(entry)
                continue
            entry["build_ok"] = True

            cleanup_stragglers(key_file, ssh_bin)
            bench_ok, bench_lines = launch_phase(key_file, ssh_bin, v["name"], "all", v["port"], v["dom"])
            entry["bench_ok"] = bench_ok
            entry["bench"] = [ln for ln in bench_lines if "[MULTIRANK-" in ln or "FAIL" in ln or "[DIAG " in ln][:4]

            if bench_ok:
                cleanup_stragglers(key_file, ssh_bin)
                tr_ok, tr_lines = launch_phase(key_file, ssh_bin, v["name"], "trace", v["port"] + 5, v["dom"])
                entry["trace_ok"] = tr_ok
                entry["ttfb"] = [ln for ln in tr_lines if "TTFB(us):" in ln or "[DISPATCH-TRACE]" in ln][:2]
                if tr_ok:
                    entry["deep"] = summarize_trace_w0(key_file, ssh_bin, f"{RUN_ROOT}/{v['name']}/T1024_rank0000_trace.json")
            results.append(entry)
    finally:
        cleanup_stragglers(key_file, ssh_bin)

    print(clean_text(json.dumps({
        "ok": True,
        "head": head_sha,
        "prior_trace_backup": backup_info,
        "results": results,
    }, ensure_ascii=False, indent=2)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
