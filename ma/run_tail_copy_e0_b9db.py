#!/usr/bin/env python3
"""A/B test Split32 tail barrier_5 fix + 1-DMA Split32ChunkMeta + DG_SPLIT32_COPY_ROWS (4/8/16)
+ DG_SPLIT32_E0_CLOS_FIRST=1 on isolated worker-4..7 + worker-12..15 of ModelArts job b9db057a (port 31586)."""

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
BUILD_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/builds/tailcopy-b9db"
TXR_PREFIX = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr-rx64p"
RUN_ROOT = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/tailcopy_b9db"
REMOTE_FILES = [
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/config.hpp",
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/transport.hpp",
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/dispatch.hpp",
    "tests/megamoe_pooled/dispatch_multirank_host.cpp",
]

PROBE_PY = r"""
import glob, json, os, subprocess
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
print("__P__" + json.dumps({"host": os.uname().nodename, "npus": len(glob.glob("/dev/davinci[0-9]*")), "idle": len(busy) == 0, "busy": busy[:3]}))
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


def parse_p50(bench_lines: list[str]) -> float:
    for ln in bench_lines:
        m = re.search(r"p50=([0-9.]+)", ln)
        if m:
            return float(m.group(1))
    return 1e9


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
        selected_workers=TARGET_WORKERS, timeout=90,
    )
    nodes = []
    blockers = []
    for idx, w in enumerate(pres.get("workers", [])):
        info = {"name": w["name"], "ip": w.get("ssh_target") or w.get("ip"), "port": w.get("ssh_port"), "node_rank": idx, "ok": w.get("ok")}
        out = w.get("stdout") or ""
        p_idx = out.find("__P__")
        if p_idx >= 0:
            info.update(json.loads(out[p_idx + 5:].splitlines()[0]))
        if not info.get("ok") or not info.get("idle"):
            blockers.append(info)
        nodes.append(info)

    poll_count = 1
    t_poll0 = time.monotonic()
    while blockers and len(nodes) == 8 and (time.monotonic() - t_poll0) < 360.0:
        time.sleep(10.0)
        poll_count += 1
        def reprobe(n):
            rc, out, _ = ssh_run(n, key_file, ssh_bin, probe_cmd, 25)
            d = dict(n)
            d["ok"] = (rc == 0)
            p_idx = out.find("__P__")
            if rc == 0 and p_idx >= 0:
                d.update(json.loads(out[p_idx + 5:].splitlines()[0]))
            else:
                d["idle"] = False
            return d
        with ThreadPoolExecutor(max_workers=8) as ex:
            nodes = list(ex.map(reprobe, nodes))
        blockers = [n for n in nodes if not n.get("ok") or not n.get("idle")]

    if blockers or len(nodes) != 8:
        print(clean_text(json.dumps({
            "ok": False, "stage": "probe_timeout",
            "polls": poll_count, "waited_s": round(time.monotonic() - t_poll0, 1),
            "nodes": nodes, "blockers": blockers,
        }, ensure_ascii=False, indent=2)))
        return 0

    master_ip = nodes[0]["ip"]

    def cleanup():
        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin, "pkill -9 -f dispatch_multirank_host >/dev/null 2>&1 || true", 20), nodes))

    tmp_dir = Path(tempfile.mkdtemp(prefix="dg_b9db_tc_"))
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

    def build(defs: str) -> tuple[bool, str]:
        sh = f"""set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
LOCAL_BUILD=/tmp/tilexr/admin/build-tc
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
        rc, out, err = run_bash(nodes[0], key_file, ssh_bin, sh, 200)
        if rc == 0:
            with ThreadPoolExecutor(max_workers=8) as ex:
                list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin, f"ls -la {BUILD_DIR}/dispatch_snapshot.o {BUILD_DIR}/dispatch_multirank_host >/dev/null", 20), nodes))
            return True, "ok"
        return False, (out + "\n" + err)[-400:]

    def launch(vname: str, phase: str, port: int, dom: int) -> tuple[bool, list[str], list[str]]:
        trace_dir = f"{RUN_ROOT}/{vname}"
        log_dir = f"/tmp/tilexr/admin/logs/tc_{vname}_{phase}"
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
  "{BUILD_DIR}/dispatch_multirank_host" \
    "{BUILD_DIR}/dispatch_snapshot.o" \
    {master_ip} {port} 64 "$r" "$d" 32 1024 \
    --backend urma --intra-node urma \
    --tilexr-prefix "{TXR_PREFIX}" \
    --tilexr-domain {dom} \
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
            return n["name"], run_bash(n, key_file, ssh_bin, sh, 120)

        with ThreadPoolExecutor(max_workers=8) as ex:
            lres = list(ex.map(one, nodes))
        ok = all(rc == 0 for _, (rc, _, _) in lres)
        r0 = strip_banner(next((out for name, (_, out, _) in lres if name == nodes[0]["name"]), ""))
        keys = ("[MULTIRANK-", "[DISPATCH-TRACE]", "TTFB(us):", "[DIAG ", "FAIL", "ERROR")
        lines = [ln.strip() for ln in r0.splitlines() if any(k in ln for k in keys)]
        diags = []
        if not ok:
            for name, (rc, out, _) in lres:
                for ln in strip_banner(out).splitlines():
                    if ("[DIAG " in ln and "err(code=0 " not in ln) or "ACL error" in ln or "Execution_Error" in ln:
                        diags.append(f"{name}: {ln.strip()[:160]}")
        return ok, lines[:12], diags[:6]

    def trace_stats(vname: str) -> dict:
        tp = f"{RUN_ROOT}/{vname}/T1024_rank0000_trace.json"
        py = f"""
import json, pathlib
p = pathlib.Path({tp!r})
if not p.is_file():
    print("__T__" + json.dumps({{"ok": False}}))
else:
    evs = [e for e in json.loads(p.read_text()).get("traceEvents", []) if e.get("ph") in ("X", "i", "I")]
    plans = sorted([e for e in evs if e.get("name") == "RecvPlanEmit"], key=lambda e: e["ts"])
    xrs = {{e["args"]["task"]: e["ts"] for e in evs if e.get("name") == "RecvXReadyPub"}}
    cps = [e for e in evs if e.get("name") == "RecvHelpCopy"]
    dends = [e for e in evs if e.get("name") == "DEndPublish"]
    b5 = [e for e in evs if e.get("name") == "PoolBarrierWait" and e["tid"] == 0]
    e0_p = [round(e["ts"], 1) for e in plans if e["tid"] == 16]
    e0_x = [round(xrs.get(e["args"]["task"], 0.0), 1) for e in plans if e["tid"] == 16]
    e2_p = [round(e["ts"], 1) for e in plans if e["tid"] == 18]
    lat = [round(xrs.get(e["args"]["task"], 0.0) - e["ts"], 2) for e in plans if e["args"]["task"] in xrs]
    xr_s = sorted(xrs.values())
    cp_mean = round(sum(e.get("dur", 0.0) for e in cps) / len(cps), 2) if cps else 0.0
    cp_max = round(max((e.get("dur", 0.0) for e in cps), default=0.0), 2)
    last_xr = round(xr_s[-1], 2) if xr_s else 0.0
    dend_ts = round(dends[0]["ts"] + dends[0].get("dur", 0.0), 2) if dends else 0.0
    b5_end = round(b5[-1]["ts"] + b5[-1].get("dur", 0.0), 2) if b5 else 0.0
    print("__T__" + json.dumps({{
        "ok": True,
        "b0_xr": round(xr_s[0], 2) if xr_s else 0,
        "b1_xr": round(xr_s[1], 2) if len(xr_s) > 1 else 0,
        "last_xr": last_xr,
        "b5_end": b5_end,
        "dend_end": dend_ts,
        "dend_gap": round(dend_ts - last_xr, 2) if dends and xr_s else 0.0,
        "plan_to_xr_mean": round(sum(lat)/len(lat), 2) if lat else 0,
        "plan_to_xr_max": max(lat) if lat else 0,
        "b0_p2x": lat[0] if lat else 0,
        "copy_cnt": len(cps),
        "copy_mean": cp_mean,
        "copy_max": cp_max,
        "e0_plan": e0_p,
        "e0_xr": e0_x,
        "e2_plan": e2_p[:5],
    }}))
"""
        b = base64.b64encode(py.encode("utf-8")).decode("ascii")
        rc, out, _ = ssh_run(nodes[0], key_file, ssh_bin, f"python3 -c 'import base64; exec(base64.b64decode(\"{b}\").decode())'", 30)
        idx = out.find("__T__")
        return json.loads(out[idx + 5:].splitlines()[0]) if (rc == 0 and idx >= 0) else {"ok": False}

    def run_one(vname: str, defs: str, port: int, dom: int) -> dict:
        rec = {"name": vname, "defs": defs}
        ok_b, msg_b = build(defs)
        rec["build_ok"] = ok_b
        if not ok_b:
            rec["build_err"] = msg_b
            return rec
        cleanup()
        ok_r, lines, diags = launch(vname, "all", port, dom)
        rec["bench_ok"] = ok_r
        rec["bench"] = [ln for ln in lines if "[MULTIRANK-" in ln or "[DIAG " in ln][:4]
        if diags:
            rec["diags"] = diags
        if ok_r:
            cleanup()
            ok_t, tlines, _ = launch(vname, "trace", port + 5, dom)
            rec["trace_ok"] = ok_t
            rec["ttfb"] = [ln for ln in tlines if "TTFB(us):" in ln or "[DISPATCH-TRACE]" in ln][:2]
            if ok_t:
                rec["deep"] = trace_stats(vname)
        return rec

    results = []
    best_overall = {"name": "", "p50": 1e9, "copy_defs": ""}
    try:
        copy_variants = [
            ("t1_tail_k4",  "",                        29800, 81),
            ("t2_copy_k8",  "-DDG_SPLIT32_COPY_ROWS=8", 29810, 82),
            ("t3_copy_k16", "-DDG_SPLIT32_COPY_ROWS=16", 29820, 83),
        ]
        for nm, defs, port, dom in copy_variants:
            r = run_one(nm, defs, port, dom)
            results.append(r)
            if r.get("bench_ok"):
                p50 = parse_p50(r.get("bench", []))
                if p50 < best_overall["p50"]:
                    best_overall = {"name": nm, "p50": p50, "copy_defs": defs}

        e0_defs = (best_overall["copy_defs"] + " -DDG_SPLIT32_E0_CLOS_FIRST=1").strip()
        r_e0 = run_one("t4_e0_clos_first", e0_defs, 29830, 84)
        results.append(r_e0)
        if r_e0.get("bench_ok"):
            p50 = parse_p50(r_e0.get("bench", []))
            if p50 < best_overall["p50"]:
                best_overall = {"name": "t4_e0_clos_first", "p50": p50, "copy_defs": e0_defs}
    finally:
        cleanup()

    saved_trace = {}
    if best_overall["name"]:
        tp = f"{RUN_ROOT}/{best_overall['name']}/T1024_rank0000_trace.json"
        rc, out, _ = ssh_run(nodes[0], key_file, ssh_bin, f"cat '{tp}'", 30)
        if rc == 0 and '{"' in out:
            raw = out[out.find('{"'):]
            dst = Path.home() / "Desktop" / f"T1024_rank0000_trace_{best_overall['name']}_{head_sha[:7]}.json"
            dst.write_text(raw, encoding="utf-8")
            saved_trace = {"remote_path": tp, "green_path": str(dst), "bytes": len(raw.encode("utf-8"))}

    print(clean_text(json.dumps({
        "ok": True,
        "head": head_sha,
        "polls": poll_count,
        "waited_s": round(time.monotonic() - t_poll0, 1),
        "best_overall": best_overall,
        "saved_trace": saved_trace,
        "results": results,
    }, ensure_ascii=False, indent=2)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
