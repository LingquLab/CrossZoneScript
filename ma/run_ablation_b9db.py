#!/usr/bin/env python3
"""Controlled 4-way single-operator 64P Dispatch ablation on b9db057a (commit 03a26b1):
  A (a_base_91cbc07):      PREISSUE=0, BACKOFF=0,  BAR5_MASK=0   (91cbc07 baseline)
  B (b_plus_5b4c4a4):      PREISSUE=0, BACKOFF=64, BAR5_MASK=15  (+5b4c4a4 barrier_5 throttle)
  C (c_plus_6f4114f):      PREISSUE=1, BACKOFF=64, BAR5_MASK=15  (+5b4c4a4 + 6f4114f default)
  D (d_6f4114f_nobackoff): PREISSUE=1, BACKOFF=0,  BAR5_MASK=15  (+6f4114f, 0-backoff + 16-iter bar5)
Also runs hot_expert (20i) on A and C. Enforces all-16-node idle/train.py gate, kills train.py before
running, and relaunches 1 train.py per idle card across all 16 nodes afterwards."""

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
BUILD_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/builds/ablation-b9db"
TXR_PREFIX = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr-rx64p"
RUN_ROOT = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/ablation_b9db"
REMOTE_FILES = [
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/config.hpp",
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/transport.hpp",
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/dispatch.hpp",
    "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/engine.hpp",
    "tests/megamoe_pooled/dispatch_multirank_host.cpp",
]

PROBE_PY = r"""
import glob, json, os, subprocess
p = subprocess.run("npu-smi info", shell=True, capture_output=True, text=True, timeout=15)
all_procs = []
blocking = []
train_cmds = []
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
        argv = []
        cwd = ""
        if pid:
            try:
                raw = open(f"/proc/{pid}/cmdline", "rb").read()
                argv = [a.decode("utf-8", "replace") for a in raw.split(b"\x00") if a]
            except Exception:
                argv = []
            try:
                cwd = os.readlink(f"/proc/{pid}/cwd")
            except Exception:
                cwd = ""
        cmd = " ".join(argv)
        desc = f"pid={pid} {cmd[:100]}" if cmd else s[:100]
        all_procs.append(desc)
        if ("train.py" in s) or ("train.py" in cmd):
            if argv and not train_cmds:
                train_cmds.append({"argv": argv, "cwd": cwd})
        else:
            blocking.append(desc)
disk_trains = sorted(glob.glob("/home/ma-user/modelarts/user-job-dir/**/train.py", recursive=True))
print("__P__" + json.dumps({
    "host": os.uname().nodename,
    "npus": len(glob.glob("/dev/davinci[0-9]*")),
    "idle_ok": len(blocking) == 0,
    "has_train": len(train_cmds) > 0,
    "train_sample": train_cmds[0] if train_cmds else None,
    "disk_train": disk_trains[-1] if disk_trains else "",
    "proc_cnt": len(all_procs),
    "blocking": blocking[:4],
}))
"""

RELAUNCH_TRAIN_PY = r"""
import glob, json, os, subprocess, sys, time
cfg = json.loads(sys.argv[1])
py_bin = cfg["py_bin"]
script = cfg["script"]
extra_args = cfg.get("extra_args", [])
cwd = cfg.get("cwd") or os.path.dirname(script) or "/home/ma-user/modelarts/user-job-dir"

def get_busy_npus():
    p = subprocess.run("npu-smi info", shell=True, capture_output=True, text=True, timeout=15)
    busy = set()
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
            if cols and cols[0].split()[0].isdigit():
                busy.add(int(cols[0].split()[0]))
    return busy

if not os.path.isfile(script):
    disk_trains = sorted(glob.glob("/home/ma-user/modelarts/user-job-dir/**/train.py", recursive=True))
    if disk_trains:
        script = disk_trains[-1]
        cwd = os.path.dirname(script)

num_npus = len(glob.glob("/dev/davinci[0-9]*"))
busy_before = get_busy_npus()
launched = []
if os.path.isfile(script) and os.path.isfile(py_bin):
    for d in range(num_npus):
        if d in busy_before:
            continue
        env = dict(os.environ)
        env["ASCEND_RT_VISIBLE_DEVICES"] = str(d)
        cmd = [py_bin, script, *extra_args]
        with open("/dev/null", "wb") as dn:
            subprocess.Popen(cmd, cwd=cwd, env=env, stdin=dn, stdout=dn, stderr=dn, start_new_session=True)
        launched.append(d)
time.sleep(5.0)
busy_after = sorted(get_busy_npus())
print("__R__" + json.dumps({
    "num_npus": num_npus,
    "script_ok": os.path.isfile(script),
    "py_ok": os.path.isfile(py_bin),
    "busy_before": sorted(busy_before),
    "launched": launched,
    "busy_after": busy_after,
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


def run_bash(node: dict, key_file: Path, ssh_bin: str, sh: str, timeout: int = 240) -> tuple[int, str, str]:
    b = base64.b64encode(sh.encode("utf-8")).decode("ascii")
    cmd = f"python3 -c 'import base64,subprocess,sys; s=base64.b64decode(\"{b}\").decode(); r=subprocess.run([\"bash\",\"-c\",s]); sys.exit(r.returncode)'"
    return ssh_run(node, key_file, ssh_bin, cmd, timeout)


def main() -> int:
    ssh_bin = ma.find_openssh_tool("ssh") or "ssh"
    parsed = ma.parse_job_text(JOB_TEXT)
    key_file = ma.find_private_key(KEY_PAIR, [Path.home() / ".ssh", Path.home(), Path.cwd()])

    b_probe = base64.b64encode(PROBE_PY.encode("utf-8")).decode("ascii")
    probe_cmd = f"python3 -c 'import base64; exec(base64.b64decode(\"{b_probe}\").decode())'"

    # Discover all 16 worker ports in batches of 4 (1 retry for missing ports).
    by_name_init: dict[str, dict] = {}
    for attempt in range(2):
        missing = [wn for wn in ALL_WORKERS if not by_name_init.get(wn, {}).get("port")]
        if not missing:
            break
        for i in range(0, len(missing), 4):
            chunk = missing[i:i + 4]
            pres = ma.run_remote(
                parsed=parsed, key_file=key_file,
                port_range=(30000, 30200), fallback_end=31000,
                exec_cmd=probe_cmd,
                selected_workers=chunk, timeout=75,
            )
            for w in pres.get("workers", []):
                info = {
                    "name": w["name"],
                    "ip": w.get("ssh_target") or w.get("ip"),
                    "port": w.get("ssh_port"),
                    "ok": bool(w.get("ok") and w.get("ssh_port")),
                }
                out = w.get("stdout") or ""
                p_idx = out.find("__P__")
                if p_idx >= 0:
                    info.update(json.loads(out[p_idx + 5:].splitlines()[0]))
                by_name_init[w["name"]] = info
        if attempt == 0 and any(not by_name_init.get(wn, {}).get("port") for wn in ALL_WORKERS):
            time.sleep(2.0)

    all_nodes = [
        by_name_init.get(wn, {"name": wn, "ip": None, "port": None, "ok": False, "idle_ok": False})
        for wn in ALL_WORKERS
    ]

    def reprobe_one(n):
        if not n.get("port") or not n.get("ip"):
            d = dict(n)
            d["ok"] = False
            d["idle_ok"] = False
            d["err"] = "missing_ssh_port"
            return d
        last_err = ""
        for attempt in range(2):
            rc, out, err = ssh_run(n, key_file, ssh_bin, probe_cmd, 25)
            p_idx = out.find("__P__")
            if rc == 0 and p_idx >= 0:
                d = dict(n)
                d["ok"] = True
                d.pop("err", None)
                d.update(json.loads(out[p_idx + 5:].splitlines()[0]))
                return d
            last_err = f"rc={rc} {err.strip()[:120]}"
            if attempt == 0:
                time.sleep(1.0)
        d = dict(n)
        d["ok"] = False
        d["idle_ok"] = False
        d["err"] = last_err
        return d

    FIRST8_PREF = ["worker-4", "worker-5", "worker-6", "worker-7", "worker-3", "worker-1", "worker-0", "worker-2"]
    LAST8_PREF  = ["worker-12", "worker-13", "worker-14", "worker-15", "worker-11", "worker-10", "worker-9", "worker-8"]

    def pick_4plus4(node_list: list[dict]) -> tuple[list[dict], list[dict]]:
        bm = {n["name"]: n for n in node_list}
        g0 = [bm[w] for w in FIRST8_PREF if bm.get(w, {}).get("ok") and bm.get(w, {}).get("idle_ok") and bm.get(w, {}).get("npus", 0) >= 8]
        g1 = [bm[w] for w in LAST8_PREF  if bm.get(w, {}).get("ok") and bm.get(w, {}).get("idle_ok") and bm.get(w, {}).get("npus", 0) >= 8]
        return g0[:4], g1[:4]

    with ThreadPoolExecutor(max_workers=4) as ex:
        all_nodes = list(ex.map(lambda n: n if (not n.get("port") or (n.get("ok") and "idle_ok" in n)) else reprobe_one(n), all_nodes))
    sel_g0, sel_g1 = pick_4plus4(all_nodes)

    poll_count = 1
    t_poll0 = time.monotonic()
    while (len(sel_g0) < 4 or len(sel_g1) < 4) and (time.monotonic() - t_poll0) < 180.0:
        time.sleep(10.0)
        poll_count += 1
        with ThreadPoolExecutor(max_workers=4) as ex:
            all_nodes = list(ex.map(lambda n: reprobe_one(n) if n.get("port") else n, all_nodes))
        sel_g0, sel_g1 = pick_4plus4(all_nodes)

    if len(sel_g0) < 4 or len(sel_g1) < 4:
        print(clean_text(json.dumps({
            "ok": False, "stage": "select_4plus4_failed",
            "polls": poll_count, "waited_s": round(time.monotonic() - t_poll0, 1),
            "first8_ready": [n["name"] for n in sel_g0],
            "last8_ready": [n["name"] for n in sel_g1],
            "all16": [
                {"name": n["name"], "ok": n.get("ok"), "port": n.get("port"),
                 "idle_ok": n.get("idle_ok"), "blocking": n.get("blocking", [])}
                for n in all_nodes
            ],
        }, ensure_ascii=False, indent=2)))
        return 0

    selected_nodes = sel_g0 + sel_g1
    reachable_nodes = [n for n in all_nodes if n.get("ok") and n.get("port")]
    unreachable_names = [n["name"] for n in all_nodes if not (n.get("ok") and n.get("port"))]

    train_cfg = {
        "py_bin": "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3",
        "script": "",
        "extra_args": [],
        "cwd": "",
    }
    for n in reachable_nodes:
        ts = n.get("train_sample")
        if ts and ts.get("argv") and len(ts["argv"]) >= 2:
            train_cfg["py_bin"] = ts["argv"][0]
            train_cfg["script"] = ts["argv"][1]
            train_cfg["extra_args"] = ts["argv"][2:]
            train_cfg["cwd"] = ts.get("cwd") or ""
            break
    if not train_cfg["script"]:
        for n in reachable_nodes:
            if n.get("disk_train"):
                train_cfg["script"] = n["disk_train"]
                break

    # Kill train.py ONLY on our 8 selected test nodes so unrelated nodes are untouched.
    killed_train_nodes = [n["name"] for n in selected_nodes if n.get("has_train")]
    if killed_train_nodes:
        def kill_train(n):
            if not n.get("has_train"):
                return
            ssh_run(n, key_file, ssh_bin, "pkill -9 -f 'train\\.py' >/dev/null 2>&1 || true", 20)
        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(kill_train, selected_nodes))
        time.sleep(2.0)

    nodes = []
    for idx, src_n in enumerate(selected_nodes):
        nd = dict(src_n)
        nd["node_rank"] = idx
        nodes.append(nd)
    master_ip = nodes[0]["ip"]

    def cleanup():
        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin, "pkill -9 -f dispatch_multirank_host >/dev/null 2>&1 || true", 20), nodes))

    def relaunch_train_all_idle() -> dict:
        if not train_cfg["script"]:
            return {"ok": False, "reason": "no_train_script_found"}
        b_rel = base64.b64encode(RELAUNCH_TRAIN_PY.encode("utf-8")).decode("ascii")
        cfg_b64 = base64.b64encode(json.dumps(train_cfg).encode("utf-8")).decode("ascii")
        cmd = (
            f"python3 -c 'import base64,sys; "
            f"code=base64.b64decode(\"{b_rel}\").decode(); "
            f"cfg=base64.b64decode(\"{cfg_b64}\").decode(); "
            f"sys.argv=[\"relaunch\",cfg]; exec(code)'"
        )
        def one_rel(n):
            for attempt in range(2):
                rc, out, _ = ssh_run(n, key_file, ssh_bin, cmd, 45)
                idx = out.find("__R__")
                if rc == 0 and idx >= 0:
                    return n["name"], json.loads(out[idx + 5:].splitlines()[0])
                if attempt == 0:
                    time.sleep(1.5)
            return n["name"], {"ok": False}
        with ThreadPoolExecutor(max_workers=4) as ex:
            res_map = dict(ex.map(one_rel, reachable_nodes))
        total_active = sum(len(v.get("busy_after", [])) for v in res_map.values() if isinstance(v, dict))
        total_launched = sum(len(v.get("launched", [])) for v in res_map.values() if isinstance(v, dict))
        return {
            "ok": True,
            "script": train_cfg["script"],
            "total_launched": total_launched,
            "total_active_cards_after": total_active,
            "nodes_summary": {k: len(v.get("busy_after", [])) for k, v in res_map.items()},
            "zero_detail": {
                k: {"script_ok": v.get("script_ok"), "py_ok": v.get("py_ok"), "launched": len(v.get("launched", []))}
                for k, v in res_map.items() if isinstance(v, dict) and len(v.get("busy_after", [])) == 0
            },
        }

    variants = [
        ("a_base_91cbc07",      "-DDG_SPLIT32_FAST_PREISSUE=0 -DDG_SPLIT32_RX_HELPER_BACKOFF=0 -DDG_SPLIT32_RX_HELPER_BAR5_MASK=0"),
        ("b_plus_5b4c4a4",      "-DDG_SPLIT32_FAST_PREISSUE=0"),
        ("c_plus_6f4114f",      ""),
        ("d_6f4114f_nobackoff", "-DDG_SPLIT32_RX_HELPER_BACKOFF=0"),
    ]

    results = []
    saved_traces = []
    head_sha = ""
    build_err = ""
    try:
        tmp_dir = Path(tempfile.mkdtemp(prefix="dg_b9db_abl_"))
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
                    build_err = f"upload:{rel} rc={p.returncode}"
                    break
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        if not build_err:
            build_lines = [
                "set -euo pipefail",
                "source /usr/local/Ascend/ascend-toolkit/set_env.sh",
                "LOCAL_BUILD=/tmp/tilexr/admin/build-abl",
                f'mkdir -p "$LOCAL_BUILD" "{BUILD_DIR}"',
                f'cd "{REMOTE_REPO}"',
                "export CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts",
                'pids=()',
            ]
            for vname, vdefs in variants:
                build_lines.append(
                    f'( bisheng -O2 --npu-arch=dav-3510 --cce-aicore-only '
                    f'-mllvm -enable-hiipu-vf-loop-unroll -mllvm -cce-aicore-dcpreload-args=false '
                    f'-Wno-deprecated-declarations -std=c++20 {vdefs} '
                    f'-Ideep_gemm/include -I"$ASCEND_HOME_PATH/include" '
                    f'-I"$ASCEND_HOME_PATH/aarch64-linux/asc/include/adv_api" -I"{TXR_PREFIX}/include" '
                    f'-c tests/megamoe_pooled/dispatch_snapshot.asc -o "$LOCAL_BUILD/{vname}.rel.o" && '
                    f'ld.lld -m aicorelinux -Ttext 0 --no-mmap-output-file '
                    f'"$LOCAL_BUILD/{vname}.rel.o" -o "$LOCAL_BUILD/{vname}.o" && '
                    f'cp "$LOCAL_BUILD/{vname}.o" "{BUILD_DIR}/{vname}.o.tmp.$$" && '
                    f'mv -f "{BUILD_DIR}/{vname}.o.tmp.$$" "{BUILD_DIR}/{vname}.o" ) & pids+=($!)'
                )
            build_lines.append(
                f'( /usr/bin/g++ -O2 -std=c++20 -pthread '
                f'-Ideep_gemm/include -I"$ASCEND_HOME_PATH/include" '
                f'-L"$ASCEND_HOME_PATH/lib64" -Wl,-rpath,"$ASCEND_HOME_PATH/lib64" '
                f'-Wl,-rpath-link,"$ASCEND_HOME_PATH/lib64" -Wl,--allow-shlib-undefined '
                f'tests/megamoe_pooled/dispatch_multirank_host.cpp '
                f'-lascendcl -lhccl -lhcomm -lc_sec -ldl -o "$LOCAL_BUILD/dispatch_multirank_host" && '
                f'cp "$LOCAL_BUILD/dispatch_multirank_host" "{BUILD_DIR}/dispatch_multirank_host.tmp.$$" && '
                f'mv -f "{BUILD_DIR}/dispatch_multirank_host.tmp.$$" "{BUILD_DIR}/dispatch_multirank_host" && '
                f'chmod +x "{BUILD_DIR}/dispatch_multirank_host" ) & pids+=($!)'
            )
            build_lines.append('for pid in "${pids[@]}"; do wait "$pid"; done')
            build_lines.append(f'ls -lh "{BUILD_DIR}"/*.o "{BUILD_DIR}/dispatch_multirank_host"')
            rc_b, out_b, err_b = run_bash(nodes[0], key_file, ssh_bin, "\n".join(build_lines), 300)
            if rc_b != 0:
                build_err = (out_b + "\n" + err_b)[-600:]
            else:
                with ThreadPoolExecutor(max_workers=8) as ex:
                    list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin, f"ls -la {BUILD_DIR}/a_base_91cbc07.o {BUILD_DIR}/c_plus_6f4114f.o {BUILD_DIR}/dispatch_multirank_host >/dev/null", 20), nodes))

        def launch(cname: str, obj_name: str, dist_args: str, phase: str, iters: int, port: int, dom: int) -> tuple[bool, list[str], list[str]]:
            trace_dir = f"{RUN_ROOT}/{cname}"
            log_dir = f"/tmp/tilexr/admin/logs/abl_{cname}_{phase}"
            extra = f"--warmup 10 --iters {iters}" if phase == "all" else f'--trace-dir "{trace_dir}"'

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
    "{BUILD_DIR}/{obj_name}.o" \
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
  d=$(grep -h "\\[DIAG" "{log_dir}"/rank_*.err 2>/dev/null | head -n 4 || true)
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
    scans = [e for e in evs if e.get("name") == "FusedRouteMetaCount"]
    dbs_by_w = {{}}
    for e in evs:
        if e.get("name") == "SendDoorbell":
            dbs_by_w.setdefault(e["tid"], []).append(e)
    gaps = []
    db0_starts = []
    db0_ends = []
    for e in scans:
        w = e["tid"]
        se = e["ts"] + e.get("dur", 0.0)
        if w in dbs_by_w:
            d0 = min(dbs_by_w[w], key=lambda x: x["ts"])
            gaps.append(d0["ts"] - se)
            db0_starts.append(d0["ts"])
            db0_ends.append(d0["ts"] + d0.get("dur", 0.0))
    plans = sorted([e for e in evs if e.get("name") == "RecvPlanEmit"], key=lambda e: e["ts"])
    xrs = {{e["args"]["task"]: e["ts"] for e in evs if e.get("name") == "RecvXReadyPub"}}
    copies = [e for e in evs if e.get("name") == "RecvHelpCopy"]
    dends = [e for e in evs if e.get("name") == "DEndPublish"]
    p2x = [xrs[e["args"]["task"]] - e["ts"] for e in plans if e["args"]["task"] in xrs]
    xr_s = sorted(xrs.values())
    b0_info = {{}}
    if plans:
        b0 = plans[0]["args"]["task"]
        pe = plans[0]["ts"] + plans[0].get("dur", 0.0)
        b0_cps = [c for c in copies if c["args"]["task"] == b0]
        b0_info = {{
            "b0_plan_s": round(plans[0]["ts"], 2),
            "b0_plan_e": round(pe, 2),
            "b0_helpers": len(b0_cps),
            "b0_wake_max": round(max((c["ts"] - pe for c in b0_cps), default=0.0), 2),
            "b0_copy_max": round(max((c["dur"] for c in b0_cps), default=0.0), 2),
        }}
    last_xr = round(xr_s[-1], 2) if xr_s else 0.0
    dend_ts = round(dends[0]["ts"] + dends[0].get("dur", 0.0), 2) if dends else 0.0
    print("__T__" + json.dumps({{
        "ok": True,
        "scan_s_min": round(min((e["ts"] for e in scans), default=0.0), 2),
        "scan_e_max": round(max((e["ts"] + e.get("dur", 0.0) for e in scans), default=0.0), 2),
        "gap_mean": round(sum(gaps) / len(gaps), 2) if gaps else 0.0,
        "db0_s_min": round(min(db0_starts), 2) if db0_starts else 0.0,
        "db0_e_min": round(min(db0_ends), 2) if db0_ends else 0.0,
        "b0_5_xr": [round(v, 2) for v in xr_s[:6]],
        "b0_info": b0_info,
        "last_xr": last_xr,
        "dend_end": dend_ts,
        "dend_gap": round(dend_ts - last_xr, 2) if dends and xr_s else 0.0,
        "p2x_mean": round(sum(p2x) / len(p2x), 2) if p2x else 0.0,
        "copy_cnt": len(copies),
        "copy_mean": round(sum(c["dur"] for c in copies) / len(copies), 2) if copies else 0.0,
    }}))
"""
            b = base64.b64encode(py.encode("utf-8")).decode("ascii")
            rc, out, _ = ssh_run(nodes[0], key_file, ssh_bin, f"python3 -c 'import base64; exec(base64.b64decode(\"{b}\").decode())'", 30)
            idx = out.find("__T__")
            return json.loads(out[idx + 5:].splitlines()[0]) if (rc == 0 and idx >= 0) else {"ok": False}

        if not build_err:
            cases = [
                ("A_base_bal",      "a_base_91cbc07",      "--route-dist balanced",   30, 29910, 120),
                ("B_bar5_bal",      "b_plus_5b4c4a4",      "--route-dist balanced",   30, 29920, 121),
                ("C_preissue_bal",  "c_plus_6f4114f",      "--route-dist balanced",   30, 29930, 122),
                ("D_pre_nobk_bal",  "d_6f4114f_nobackoff", "--route-dist balanced",   30, 29940, 123),
                ("A_base_hotexp",   "a_base_91cbc07",      "--route-dist hot_expert", 20, 29950, 124),
                ("C_preissue_hot",  "c_plus_6f4114f",      "--route-dist hot_expert", 20, 29960, 125),
            ]
            for cname, obj_name, dargs, iters, port, dom in cases:
                rec = {"name": cname, "obj": obj_name, "args": dargs, "iters": iters}
                cleanup()
                ok_r, lines, diags = launch(cname, obj_name, dargs, "all", iters, port, dom)
                rec["bench_ok"] = ok_r
                rec["bench"] = [ln for ln in lines if "[MULTIRANK-" in ln or "[DIAG" in ln][:8]
                if diags:
                    rec["diags"] = diags
                if ok_r:
                    cleanup()
                    ok_t, tlines, _ = launch(cname, obj_name, dargs, "trace", iters, port + 5, dom)
                    rec["trace_ok"] = ok_t
                    rec["ttfb"] = [ln for ln in tlines if "TTFB(us):" in ln or "[DISPATCH-TRACE]" in ln][:2]
                    if ok_t:
                        rec["deep"] = trace_stats(cname)
                        if cname in ("A_base_bal", "C_preissue_bal"):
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
        train_restore = relaunch_train_all_idle()

    print(clean_text(json.dumps({
        "ok": not bool(build_err),
        "head": head_sha,
        "build_err": build_err,
        "selected_nodes": [{"name": n["name"], "host": n.get("host"), "ip": n["ip"], "port": n["port"]} for n in nodes],
        "unreachable_nodes": unreachable_names,
        "all16_polls": poll_count,
        "all16_waited_s": round(time.monotonic() - t_poll0, 1),
        "killed_train_nodes": killed_train_nodes,
        "train_restore": train_restore,
        "saved_traces": saved_traces,
        "results": results,
    }, ensure_ascii=False, indent=2)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
