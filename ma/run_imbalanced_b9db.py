#!/usr/bin/env python3
"""Imbalanced routing verification & benchmark suite for Split32 (default PACKED_INBOX=1, CAP=1024, ANTI_INCAST=2).
Polls ALL 16 nodes of b9db057a until every node is idle or only running train.py, then runs 64P suite on
isolated worker-4..7 + worker-12..15."""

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

ALL_WORKERS = [f"worker-{i}" for i in range(16)]
TARGET_WORKERS = [
    "worker-4", "worker-5", "worker-6", "worker-7",
    "worker-12", "worker-13", "worker-14", "worker-15",
]
ENTRY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = 31586
KEY_PAIR = "public_huabei3_fp8"
REPO_URL = "https://github.com/LingquLab/DeepGEMM-Ascend.git"
BRANCH = "codex/megamoe-pooled-dispatch-32core"
REMOTE_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-split32"
BUILD_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/builds/imbal-b9db"
TXR_PREFIX = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr-rx64p"
RUN_ROOT = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/imbal_b9db"
REMOTE_FILES = [
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/config.hpp",
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/transport.hpp",
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/dispatch.hpp",
    "tests/megamoe_pooled/dispatch_multirank_host.cpp",
]

# Idle predicate: node is OK if npu-smi shows NO running processes OR every running process's
# /proc/<pid>/cmdline (or npu-smi line) contains train.py.
PROBE_PY = r"""
import glob, json, os, re, subprocess
p = subprocess.run("npu-smi info", shell=True, capture_output=True, text=True, timeout=15)
all_procs = []
blocking = []
in_p = False
for ln in p.stdout.splitlines():
    if "Process id" in ln:
        in_p = True
        continue
    if in_p:
        s = ln.strip()
        if not s or s.startswith("+") or s.startswith("=") or "No running processes" in s:
            continue
        cols = [c.strip() for c in s.strip("|").split("|")]
        pid = cols[1] if len(cols) >= 3 and cols[1].isdigit() else ""
        cmd = ""
        if pid:
            try:
                cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\x00", b" ").decode("utf-8", "replace").strip()
            except Exception:
                cmd = ""
        desc = f"pid={pid} {cmd[:80]}" if cmd else s[:80]
        all_procs.append(desc)
        if ("train.py" not in s) and ("train.py" not in cmd):
            blocking.append(desc)
print("__P__" + json.dumps({
    "host": os.uname().nodename,
    "npus": len(glob.glob("/dev/davinci[0-9]*")),
    "idle_ok": len(blocking) == 0,
    "all_procs": all_procs[:4],
    "blocking": blocking[:4],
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

    b_probe = base64.b64encode(PROBE_PY.encode("utf-8")).decode("ascii")
    probe_cmd = f"python3 -c 'import base64; exec(base64.b64decode(\"{b_probe}\").decode())'"
    pres = ma.run_remote(
        parsed=parsed, key_file=key_file,
        port_range=(30000, 30200), fallback_end=31000,
        exec_cmd=probe_cmd,
        selected_workers=ALL_WORKERS, timeout=90,
    )
    all_nodes = []
    blockers = []
    for w in pres.get("workers", []):
        info = {"name": w["name"], "ip": w.get("ssh_target") or w.get("ip"), "port": w.get("ssh_port"), "ok": w.get("ok")}
        out = w.get("stdout") or ""
        p_idx = out.find("__P__")
        if p_idx >= 0:
            info.update(json.loads(out[p_idx + 5:].splitlines()[0]))
        if not info.get("ok") or not info.get("idle_ok"):
            blockers.append(info)
        all_nodes.append(info)

    def reprobe_one(n):
        for attempt in range(2):
            rc, out, _ = ssh_run(n, key_file, ssh_bin, probe_cmd, 25)
            p_idx = out.find("__P__")
            if rc == 0 and p_idx >= 0:
                d = dict(n)
                d["ok"] = True
                d.update(json.loads(out[p_idx + 5:].splitlines()[0]))
                return d
            if attempt == 0:
                time.sleep(1.0)
        d = dict(n)
        d["ok"] = False
        d["idle_ok"] = False
        return d

    # Initial probe retry for any SSH MaxStartups transient drops
    with ThreadPoolExecutor(max_workers=4) as ex:
        all_nodes = list(ex.map(lambda n: n if n.get("ok") else reprobe_one(n), all_nodes))
    blockers = [n for n in all_nodes if not n.get("ok") or not n.get("idle_ok")]

    poll_count = 1
    t_poll0 = time.monotonic()
    while blockers and len(all_nodes) == 16 and (time.monotonic() - t_poll0) < 360.0:
        time.sleep(10.0)
        poll_count += 1
        with ThreadPoolExecutor(max_workers=4) as ex:
            all_nodes = list(ex.map(reprobe_one, all_nodes))
        blockers = [n for n in all_nodes if not n.get("ok") or not n.get("idle_ok")]

    if blockers or len(all_nodes) != 16:
        print(clean_text(json.dumps({
            "ok": False, "stage": "probe_all16_timeout",
            "polls": poll_count, "waited_s": round(time.monotonic() - t_poll0, 1),
            "blockers": [{"name": b["name"], "ok": b.get("ok"), "blocking": b.get("blocking", [])} for b in blockers],
        }, ensure_ascii=False, indent=2)))
        return 0

    by_name = {n["name"]: n for n in all_nodes}
    nodes = []
    for idx, wn in enumerate(TARGET_WORKERS):
        nd = dict(by_name[wn])
        nd["node_rank"] = idx
        nodes.append(nd)
    master_ip = nodes[0]["ip"]

    def cleanup():
        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin, "pkill -9 -f dispatch_multirank_host >/dev/null 2>&1 || true", 20), nodes))

    tmp_dir = Path(tempfile.mkdtemp(prefix="dg_b9db_imbal_"))
    head_sha = ""
    try:
        repo_dir = tmp_dir / "repo"
        subprocess.run(
            ["git", "clone", "--quiet", "--depth", "5", "--branch", BRANCH, REPO_URL, str(repo_dir)],
            check=True, capture_output=True, text=True, timeout=90,
        )
        head_sha = subprocess.check_output(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], text=True).strip()
        base = ssh_base_args(nodes[0], key_file, ssh_bin)
        for rel in REMOTE_FILES:
            blob = (repo_dir / rel).read_bytes()
            dst = f"{REMOTE_REPO}/{rel}"
            p = subprocess.run([*base, f"cat > '{dst}.tmp' && mv -f '{dst}.tmp' '{dst}'"],
                               input=blob, capture_output=True, timeout=60)
            if p.returncode != 0:
                print(json.dumps({"ok": False, "stage": f"upload:{rel}", "rc": p.returncode}))
                return 0
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    # Build device once + host_ai2 (default) + host_ai0 (comparison for hot_rank)
    sh_build = f"""set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
LOCAL_BUILD=/tmp/tilexr/admin/build-imbal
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
cp "$LOCAL_BUILD/dispatch_snapshot.o" "{BUILD_DIR}/dispatch_snapshot.o.tmp.$$"
mv -f "{BUILD_DIR}/dispatch_snapshot.o.tmp.$$" "{BUILD_DIR}/dispatch_snapshot.o"

/usr/bin/g++ -O2 -std=c++20 -pthread \
  -Ideep_gemm/include -I"$ASCEND_HOME_PATH/include" \
  -L"$ASCEND_HOME_PATH/lib64" -Wl,-rpath,"$ASCEND_HOME_PATH/lib64" \
  -Wl,-rpath-link,"$ASCEND_HOME_PATH/lib64" -Wl,--allow-shlib-undefined \
  tests/megamoe_pooled/dispatch_multirank_host.cpp \
  -lascendcl -lhccl -lhcomm -lc_sec -ldl -o "$LOCAL_BUILD/host_ai2"
cp "$LOCAL_BUILD/host_ai2" "{BUILD_DIR}/host_ai2.tmp.$$"
mv -f "{BUILD_DIR}/host_ai2.tmp.$$" "{BUILD_DIR}/host_ai2"
chmod +x "{BUILD_DIR}/host_ai2"

/usr/bin/g++ -O2 -std=c++20 -pthread -DDG_SPLIT32_ANTI_INCAST=0 \
  -Ideep_gemm/include -I"$ASCEND_HOME_PATH/include" \
  -L"$ASCEND_HOME_PATH/lib64" -Wl,-rpath,"$ASCEND_HOME_PATH/lib64" \
  -Wl,-rpath-link,"$ASCEND_HOME_PATH/lib64" -Wl,--allow-shlib-undefined \
  tests/megamoe_pooled/dispatch_multirank_host.cpp \
  -lascendcl -lhccl -lhcomm -lc_sec -ldl -o "$LOCAL_BUILD/host_ai0"
cp "$LOCAL_BUILD/host_ai0" "{BUILD_DIR}/host_ai0.tmp.$$"
mv -f "{BUILD_DIR}/host_ai0.tmp.$$" "{BUILD_DIR}/host_ai0"
chmod +x "{BUILD_DIR}/host_ai0"
"""
    rc_b, out_b, err_b = run_bash(nodes[0], key_file, ssh_bin, sh_build, 240)
    if rc_b != 0:
        print(clean_text(json.dumps({"ok": False, "stage": "build", "err": (out_b + "\n" + err_b)[-600:]})))
        return 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin, f"ls -la {BUILD_DIR}/dispatch_snapshot.o {BUILD_DIR}/host_ai2 {BUILD_DIR}/host_ai0 >/dev/null", 20), nodes))

    def launch(cname: str, bin_name: str, dist_args: str, phase: str, port: int, dom: int) -> tuple[bool, list[str], list[str]]:
        trace_dir = f"{RUN_ROOT}/{cname}"
        log_dir = f"/tmp/tilexr/admin/logs/imbal_{cname}_{phase}"
        extra = "--warmup 10 --iters 20" if phase == "all" else f'--trace-dir "{trace_dir}"'

        def one(n):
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
  "{BUILD_DIR}/{bin_name}" \
    "{BUILD_DIR}/dispatch_snapshot.o" \
    {master_ip} {port} 64 "$r" "$d" 32 1024 \
    --backend urma --intra-node urma \
    --tilexr-prefix "{TXR_PREFIX}" \
    --tilexr-domain {dom} \
    --split32 1 --send-order out_fm_first --rank-cq 0 \
    --clock-align 1 --clock-align-lead-us 50000 \
    {dist_args} --phase {phase} --t-list 1024 {extra} \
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
if [ "$fail" -ne 0 ]; then
  d=$(grep -h "\\[DIAG " "{log_dir}"/rank_*.err 2>/dev/null | head -n 4 || true)
  if [ -n "$d" ]; then
    echo "$d"
  else
    head -n 6 "{log_dir}"/rank_*.err 2>/dev/null | head -n 12 || true
  fi
fi
exit $fail
"""
            return n["name"], run_bash(n, key_file, ssh_bin, sh, 150)

        with ThreadPoolExecutor(max_workers=8) as ex:
            lres = list(ex.map(one, nodes))
        ok = all(rc == 0 for _, (rc, _, _) in lres)
        r0 = strip_banner(next((out for name, (_, out, _) in lres if name == nodes[0]["name"]), ""))
        keys = ("[MULTIRANK-", "[DISPATCH-TRACE]", "TTFB(us):", "[DIAG", "FAIL", "ERROR")
        lines = [ln.strip() for ln in r0.splitlines() if any(k in ln for k in keys)]
        diags = []
        if not ok:
            for name, (rc, out, _) in lres:
                for ln in strip_banner(out).splitlines():
                    if ("[DIAG" in ln and "err(code=0 " not in ln) or "ACL error" in ln or "Execution_Error" in ln or "FAIL" in ln:
                        diags.append(f"{name}: {ln.strip()[:160]}")
        return ok, lines[:14], diags[:6]

    def trace_stats(cname: str) -> dict:
        tp = f"{RUN_ROOT}/{cname}/T1024_rank0000_trace.json"
        py = f"""
import json, pathlib
p = pathlib.Path({tp!r})
if not p.is_file():
    print("__T__" + json.dumps({{"ok": False}}))
else:
    evs = [e for e in json.loads(p.read_text()).get("traceEvents", []) if e.get("ph") in ("X", "i", "I")]
    plans = sorted([e for e in evs if e.get("name") == "RecvPlanEmit"], key=lambda e: e["ts"])
    xrs = {{e["args"]["task"]: e["ts"] for e in evs if e.get("name") == "RecvXReadyPub"}}
    copies = [e["dur"] for e in evs if e.get("name") == "RecvHelpCopy"]
    dends = [e for e in evs if e.get("name") == "DEndPublish"]
    p2x = [xrs[e["args"]["task"]] - e["ts"] for e in plans if e["args"]["task"] in xrs]
    xr_s = sorted(xrs.values())
    last_xr = round(xr_s[-1], 2) if xr_s else 0.0
    dend_ts = round(dends[0]["ts"] + dends[0].get("dur", 0.0), 2) if dends else 0.0
    print("__T__" + json.dumps({{
        "ok": True,
        "n_plans": len(plans),
        "b0_xr": round(xr_s[0], 2) if xr_s else 0,
        "last_xr": last_xr,
        "dend_end": dend_ts,
        "dend_gap": round(dend_ts - last_xr, 2) if dends and xr_s else 0.0,
        "p2x_mean": round(sum(p2x) / len(p2x), 2) if p2x else 0.0,
        "p2x_max": round(max(p2x), 2) if p2x else 0.0,
        "copy_cnt": len(copies),
        "copy_mean": round(sum(copies) / len(copies), 2) if copies else 0.0,
    }}))
"""
        b = base64.b64encode(py.encode("utf-8")).decode("ascii")
        rc, out, _ = ssh_run(nodes[0], key_file, ssh_bin, f"python3 -c 'import base64; exec(base64.b64decode(\"{b}\").decode())'", 30)
        idx = out.find("__T__")
        return json.loads(out[idx + 5:].splitlines()[0]) if (rc == 0 and idx >= 0) else {"ok": False}

    cases = [
        ("c0_balanced_ai2", "host_ai2", "--route-dist balanced",                  29940, 100),
        ("c1_hot_expert",   "host_ai2", "--route-dist hot_expert",                29950, 101),
        ("c2_zipf_a06",     "host_ai2", "--route-dist zipf --route-alpha 0.6",    29960, 102),
        ("c3_hot_rank_ai2", "host_ai2", "--route-dist hot_rank",                  29970, 103),
        ("c4_hot_rank_ai0", "host_ai0", "--route-dist hot_rank",                  29980, 104),
        ("c5_extreme_exp",  "host_ai2", "--route-dist extreme_exp",               29990, 105),
    ]
    results = []
    saved_traces = []
    try:
        for cname, bin_name, dargs, port, dom in cases:
            rec = {"name": cname, "bin": bin_name, "args": dargs}
            cleanup()
            ok_r, lines, diags = launch(cname, bin_name, dargs, "all", port, dom)
            rec["bench_ok"] = ok_r
            rec["bench"] = [ln for ln in lines if "[MULTIRANK-" in ln or "[DIAG" in ln][:8]
            if diags:
                rec["diags"] = diags
            if ok_r:
                cleanup()
                ok_t, tlines, _ = launch(cname, bin_name, dargs, "trace", port + 5, dom)
                rec["trace_ok"] = ok_t
                rec["ttfb"] = [ln for ln in tlines if "TTFB(us):" in ln or "[DISPATCH-TRACE]" in ln][:2]
                if ok_t:
                    rec["deep"] = trace_stats(cname)
                    if cname in ("c1_hot_expert", "c2_zipf_a06", "c3_hot_rank_ai2"):
                        tp = f"{RUN_ROOT}/{cname}/T1024_rank0000_trace.json"
                        rc_c, out_c, _ = ssh_run(nodes[0], key_file, ssh_bin, f"cat '{tp}'", 30)
                        if rc_c == 0 and '{"' in out_c:
                            raw = out_c[out_c.find('{"'):]
                            dst = Path.home() / "Desktop" / f"T1024_rank0000_trace_{cname}_{head_sha[:7]}.json"
                            dst.write_text(raw, encoding="utf-8")
                            saved_traces.append({"name": cname, "green_path": str(dst), "bytes": len(raw.encode("utf-8"))})
            results.append(rec)
    finally:
        cleanup()

    print(clean_text(json.dumps({
        "ok": True,
        "head": head_sha,
        "all16_polls": poll_count,
        "all16_waited_s": round(time.monotonic() - t_poll0, 1),
        "all16_procs": {n["name"]: n.get("all_procs", []) for n in all_nodes if n.get("all_procs")},
        "saved_traces": saved_traces,
        "results": results,
    }, ensure_ascii=False, indent=2)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
