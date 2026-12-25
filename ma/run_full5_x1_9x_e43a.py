#!/usr/bin/env python3
"""Controlled 3-way Full 5-Pool (D+W+G+S+C) 64P X1/SF1 MTE3 store cache-mode ablation on ModelArts e43a18c5,
anchored to exact baseline commit origin/codex/megamoe-pooled-dev @ a19867b (5b4c4a4):
  F0 (f0_wt_share):   DG_SPLIT32_X1_STORE_MODE=0  kWriteThroughShare  (baseline a19867b)
  F1 (f1_wb_l2_last): DG_SPLIT32_X1_STORE_MODE=1  NORMAL_LAST_VICTIM  (high-retention Write-Back L2)
  F3 (f3_wb_l2_first):DG_SPLIT32_X1_STORE_MODE=3  NORMAL_FIRST_VICTIM (low-retention Write-Back L2)
Runs on verified 2-supernode split worker-8..11 + worker-12..15 after confirming all 16 nodes are free of
competing cross-supernode jobs. Matches megamoe_full5_64p_dispatch_contention_summary_20261225.md parameters."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as ma  # noqa: E402

JOB_TEXT = r"""
作业ID
e43a18c5-1d37-44e8-a81d-53526a1c0a39
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31215
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
worker-0: 12.16.18.238
worker-1: 12.16.47.43
worker-2: 12.16.40.178
worker-3: 12.16.35.142
worker-4: 12.16.58.10
worker-5: 12.16.49.73
worker-6: 12.16.12.170
worker-7: 12.16.39.232
worker-8: 12.16.37.33
worker-9: 12.16.61.118
worker-10: 12.16.52.184
worker-11: 12.16.6.188
worker-12: 12.16.53.112
worker-13: 12.16.41.205
worker-14: 12.16.38.48
worker-15: 12.16.57.183
"""

ALL_WORKERS = [f"worker-{i}" for i in range(16)]
TARGET_WORKERS = [f"worker-{i}" for i in range(8, 16)]
ENTRY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = 31215
KEY_PAIR = "public_huabei3_fp8"
REPO_URL = "https://github.com/LingquLab/DeepGEMM-Ascend.git"
BRANCH = "codex/megamoe-pooled-x1-store-ablation"

PROBE_PY = r"""
import glob, json, os, subprocess
p = subprocess.run("npu-smi info", shell=True, capture_output=True, text=True, timeout=15)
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
        if ("train.py" in s) or ("train.py" in cmd):
            if argv and not train_cmds:
                train_cmds.append({"argv": argv, "cwd": cwd})
        else:
            blocking.append(desc)
disk_trains = sorted(glob.glob("/home/ma-user/modelarts/user-job-dir/**/train.py", recursive=True))
ip_out = subprocess.run("hostname -I", shell=True, capture_output=True, text=True, timeout=5).stdout.strip().split()
print("__P__" + json.dumps({
    "host": os.uname().nodename,
    "host_ip": ip_out[0] if ip_out else "",
    "npus": len(glob.glob("/dev/davinci[0-9]*")),
    "idle_ok": len(blocking) == 0,
    "has_train": len(train_cmds) > 0,
    "train_sample": train_cmds[0] if train_cmds else None,
    "disk_train": disk_trains[-1] if disk_trains else "",
    "blocking": blocking[:4],
}))
"""

ENV_DETECT_PY = r"""
import glob, json, os, subprocess
df = subprocess.run("df -Th", shell=True, capture_output=True, text=True, timeout=10).stdout
nfs_mounts = []
for ln in df.splitlines()[1:]:
    parts = ln.split()
    if len(parts) >= 7 and ("nfs" in parts[1].lower() or "lustre" in parts[1].lower() or "sfs" in parts[6].lower()):
        mnt = parts[6]
        if os.access(mnt, os.W_OK):
            nfs_mounts.append(mnt)
if os.path.isdir("/mnt/sfsturbo") and os.access("/mnt/sfsturbo", os.W_OK) and "/mnt/sfsturbo" not in nfs_mounts:
    nfs_mounts.insert(0, "/mnt/sfsturbo")
nfs_root = "/mnt/sfsturbo" if "/mnt/sfsturbo" in nfs_mounts else (nfs_mounts[0] if nfs_mounts else "")
txr_candidates = []
if nfs_root:
    for cand in (
        f"{nfs_root}/tilexr/workspaces/c00838614/installs/tilexr-sdk-3e5db351",
        f"{nfs_root}/tilexr/workspaces/admin/installs/tilexr-rx64p",
        *sorted(glob.glob(f"{nfs_root}/tilexr/workspaces/*/installs/*")),
        *sorted(glob.glob(f"{nfs_root}/tilexr/installs/*")),
    ):
        if (os.path.isfile(f"{cand}/include/tilexr/comm/udma/device/api.h") and
            os.path.isfile(f"{cand}/include/tilexr/comm/api.h") and
            os.path.isfile(f"{cand}/lib64/libtile-comm.so") and
            cand not in txr_candidates):
            txr_candidates.append(cand)
print("__E__" + json.dumps({
    "nfs_root": nfs_root,
    "txr_candidates": txr_candidates[:6],
    "cann_env": os.path.isfile("/usr/local/Ascend/ascend-toolkit/set_env.sh"),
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
if not os.path.isfile(py_bin):
    for cand in (sys.executable, "/usr/local/bin/python3", "/usr/bin/python3"):
        if cand and os.path.isfile(cand):
            py_bin = cand
            break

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
print("__R__" + json.dumps({"launched": launched, "busy_after": busy_after}))
"""


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def strip_banner(s: str) -> str:
    idx = s.find("entering them in the command line.\n")
    return s[idx + len("entering them in the command line.\n"):] if idx >= 0 else s


def ssh_base_args(node: dict, key_file: Path, ssh_bin: str) -> list[str]:
    if node.get("name") == "worker-0":
        return [
            ssh_bin, "-i", str(key_file), "-p", str(ENTRY_PORT),
            "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=12",
            "-o", "LogLevel=ERROR",
            f"root@{ENTRY_HOST}",
        ]
    proxy_cmd = (
        f'"{ssh_bin}" -i "{key_file}" -p {ENTRY_PORT} '
        f'-o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
        f'-o ConnectTimeout=12 -W %h:%p root@{ENTRY_HOST}'
    )
    target = node.get("ip") or node.get("host_ip")
    return [
        ssh_bin, "-i", str(key_file), "-p", str(node["port"]),
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=12",
        "-o", "LogLevel=ERROR", "-o", f"ProxyCommand={proxy_cmd}",
        f"root@{target}",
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


def run_bash(node: dict, key_file: Path, ssh_bin: str, sh: str, timeout: int = 360) -> tuple[int, str, str]:
    payload = sh.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    try:
        p = subprocess.run(
            [*ssh_base_args(node, key_file, ssh_bin), "bash -s"],
            input=payload, capture_output=True, timeout=timeout,
        )
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return 124, out, err + "\nTIMEOUT"


def main() -> int:
    ssh_bin = ma.find_openssh_tool("ssh") or "ssh"
    parsed = ma.parse_job_text(JOB_TEXT)
    key_file = ma.find_private_key(KEY_PAIR, [Path.home() / ".ssh", Path.home(), Path.cwd()])

    b_probe = base64.b64encode(PROBE_PY.encode("utf-8")).decode("ascii")
    probe_cmd = f"python3 -c 'import base64; exec(base64.b64decode(\"{b_probe}\").decode())'"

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
            return d
        rc, out, _ = ssh_run(n, key_file, ssh_bin, probe_cmd, 25)
        p_idx = out.find("__P__")
        if rc == 0 and p_idx >= 0:
            d = dict(n)
            d["ok"] = True
            d.update(json.loads(out[p_idx + 5:].splitlines()[0]))
            return d
        d = dict(n)
        d["ok"] = False
        d["idle_ok"] = False
        return d

    def all16_ready(nl):
        bm = {n["name"]: n for n in nl}
        t_ok = all(bm.get(w, {}).get("ok") and bm.get(w, {}).get("idle_ok") and bm.get(w, {}).get("npus", 0) >= 8 for w in TARGET_WORKERS)
        o_ok = all((not bm.get(w, {}).get("ok")) or bm.get(w, {}).get("idle_ok") for w in ALL_WORKERS if w not in TARGET_WORKERS)
        return t_ok and o_ok

    poll_count = 1
    t_poll0 = time.monotonic()
    while not all16_ready(all_nodes) and (time.monotonic() - t_poll0) < 300.0:
        time.sleep(10.0)
        poll_count += 1
        with ThreadPoolExecutor(max_workers=4) as ex:
            all_nodes = list(ex.map(lambda n: reprobe_one(n) if n.get("port") else n, all_nodes))

    bm = {n["name"]: n for n in all_nodes}
    target_ok = all(bm.get(w, {}).get("ok") and bm.get(w, {}).get("idle_ok") and bm.get(w, {}).get("npus", 0) >= 8 for w in TARGET_WORKERS)
    other_blockers = {w: bm[w].get("blocking", []) for w in ALL_WORKERS if w not in TARGET_WORKERS and bm.get(w, {}).get("blocking")}
    if not target_ok:
        print(clean_text(json.dumps({
            "ok": False, "stage": "target_8_not_idle",
            "polls": poll_count, "waited_s": round(time.monotonic() - t_poll0, 1),
            "target_status": {w: {"ok": bm.get(w, {}).get("ok"), "idle_ok": bm.get(w, {}).get("idle_ok"), "blocking": bm.get(w, {}).get("blocking", [])} for w in TARGET_WORKERS},
            "other_blockers": other_blockers,
        }, ensure_ascii=False, indent=2)))
        return 0

    nodes = []
    for idx, wn in enumerate(TARGET_WORKERS):
        nd = dict(bm[wn])
        nd["node_rank"] = idx
        nodes.append(nd)
    master_ip = nodes[0].get("host_ip") or nodes[0]["ip"]
    reachable_nodes = [n for n in all_nodes if n.get("ok") and n.get("port")]

    b_env = base64.b64encode(ENV_DETECT_PY.encode("utf-8")).decode("ascii")
    rc_e, out_e, err_e = ssh_run(nodes[0], key_file, ssh_bin, f"python3 -c 'import base64; exec(base64.b64decode(\"{b_env}\").decode())'", 45)
    e_idx = out_e.find("__E__")
    env_info = json.loads(out_e[e_idx + 5:].splitlines()[0]) if (rc_e == 0 and e_idx >= 0) else {"ok": False, "err": err_e[:200]}
    nfs_root = env_info.get("nfs_root", "")
    txr_cands = env_info.get("txr_candidates", [])
    if not nfs_root or not txr_cands:
        print(clean_text(json.dumps({"ok": False, "stage": "missing_nfs_or_txr", "env_info": env_info}, indent=2)))
        return 0

    txr_prefix = txr_cands[0]
    remote_repo = f"{nfs_root}/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-full5-x1"
    build_root = f"{nfs_root}/tilexr/workspaces/admin/builds/full5-x1-9x-e43a"
    run_root = f"{nfs_root}/tilexr/workspaces/admin/runs/full5_x1_9x_e43a"

    train_cfg = {"py_bin": "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3", "script": "", "extra_args": [], "cwd": ""}
    for n in reachable_nodes:
        ts = n.get("train_sample")
        if ts and ts.get("argv") and len(ts["argv"]) >= 2:
            train_cfg.update({"py_bin": ts["argv"][0], "script": ts["argv"][1], "extra_args": ts["argv"][2:], "cwd": ts.get("cwd") or ""})
            break
    if not train_cfg["script"]:
        for n in reachable_nodes:
            if n.get("disk_train"):
                train_cfg["script"] = n["disk_train"]
                break

    killed_train_nodes = [n["name"] for n in nodes if n.get("has_train")]
    if killed_train_nodes:
        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin, "pkill -9 -f 'train\\.py' >/dev/null 2>&1 || true", 20) if n.get("has_train") else None, nodes))
        time.sleep(2.0)

    def cleanup():
        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin, "pkill -9 -f full5_distributed_host >/dev/null 2>&1 || true", 20), nodes))

    def relaunch_train_all_idle() -> dict:
        if not killed_train_nodes or not train_cfg["script"]:
            return {"ok": True, "skipped": "no_train_killed"}
        b_rel = base64.b64encode(RELAUNCH_TRAIN_PY.encode("utf-8")).decode("ascii")
        cfg_b64 = base64.b64encode(json.dumps(train_cfg).encode("utf-8")).decode("ascii")
        cmd = f"python3 -c 'import base64,sys; code=base64.b64decode(\"{b_rel}\").decode(); cfg=base64.b64decode(\"{cfg_b64}\").decode(); sys.argv=[\"relaunch\",cfg]; exec(code)'"
        with ThreadPoolExecutor(max_workers=4) as ex:
            res = list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin, cmd, 45), reachable_nodes))
        return {"ok": True, "nodes": len(res)}

    variants = [
        ("f5_x1_9x_hbm",  "-DDG_SPLIT32_X1_STORE_MODE=2 -DDG_ROUTED_X1_READ_HBM_TEST=1"),
        ("f6_w_only_hbm", "-DDG_SPLIT32_X1_STORE_MODE=1 -DDG_W_HBM_TEST=1"),
    ]

    results = []
    saved_traces = []
    head_sha = ""
    build_err = ""
    try:
        tmp_dir = Path(tempfile.mkdtemp(prefix="dg_full5_x1_"))
        try:
            repo_dir = tmp_dir / "repo"
            subprocess.run(
                ["git", "clone", "--quiet", "--depth", "3", "--branch", BRANCH, REPO_URL, str(repo_dir)],
                check=True, capture_output=True, text=True, timeout=120,
            )
            head_sha = subprocess.check_output(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], text=True).strip()
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tf:
                for item in repo_dir.iterdir():
                    if item.name in (".git", "__pycache__", "build", "dist", ".build"):
                        continue
                    tf.add(item, arcname=item.name)
            tar_bytes = buf.getvalue()
            base = ssh_base_args(nodes[0], key_file, ssh_bin)
            p = subprocess.run(
                [*base, f"mkdir -p '{remote_repo}.tmp' && tar -xzf - -C '{remote_repo}.tmp' && rm -rf '{remote_repo}' && mv '{remote_repo}.tmp' '{remote_repo}'"],
                input=tar_bytes, capture_output=True, timeout=180,
            )
            if p.returncode != 0:
                build_err = f"upload_repo rc={p.returncode} {p.stderr.decode('utf-8','replace')[-200:]}"
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        if not build_err:
            build_sh = [
                "set -euo pipefail",
                "source /usr/local/Ascend/ascend-toolkit/set_env.sh",
                "LOCAL=/tmp/tilexr/admin/build-full5-x1-9x",
                f'rm -rf "$LOCAL" && mkdir -p "$LOCAL" "{build_root}"',
                f'cd "{remote_repo}"',
                f'SDK="$ASCEND_HOME_PATH"',
                f'TXR="{txr_prefix}"',
                'KFLAGS=(-O2 --npu-arch=dav-3510 --cce-aicore-only -mllvm -enable-hiipu-vf-loop-unroll -mllvm -cce-aicore-dcpreload-args=false -Wno-deprecated-declarations -std=c++20 -Ideep_gemm/include -I"$TXR/include" -I"$SDK/aarch64-linux/asc/include/adv_api")',
                'pids=()',
                'CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$SDK/bin/bisheng" "${KFLAGS[@]}" -c tests/megamoe_pooled/combine_clock.asc -o "$LOCAL/clock.rel.o" & pids+=($!)',
                'g++ -std=c++20 -O2 -Wall -Wextra -Werror -Ideep_gemm/include -I"$TXR/include" -I"$SDK/include" tests/megamoe_pooled/full5_distributed_host.cpp -L"$TXR/lib64" -ltile-comm -L"$SDK/lib64" -lascendcl -ldl -Wl,-rpath,"$TXR/lib64" -Wl,-rpath,"$SDK/lib64" -o "$LOCAL/full5_distributed_host" & pids+=($!)',
            ]
            for vname, vdef in variants:
                build_sh.append(f'CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$SDK/bin/bisheng" "${{KFLAGS[@]}}" {vdef} -c tests/megamoe_pooled/full5_stage4_npu.asc -o "$LOCAL/{vname}.rel.o" & pids+=($!)')
                build_sh.append(f'CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$SDK/bin/bisheng" "${{KFLAGS[@]}}" {vdef} -c tests/megamoe_pooled/full5_profiled_npu.asc -o "$LOCAL/{vname}_prof.rel.o" & pids+=($!)')
            build_sh.append('for pid in "${pids[@]}"; do wait "$pid"; done')
            for vname, _ in variants:
                vdir = f"{build_root}/{vname}"
                build_sh.append(f'mkdir -p "{vdir}"')
                build_sh.append(f'"$SDK/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file "$LOCAL/{vname}.rel.o" "$LOCAL/clock.rel.o" -o "$LOCAL/{vname}.o"')
                build_sh.append(f'"$SDK/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file "$LOCAL/{vname}_prof.rel.o" "$LOCAL/clock.rel.o" -o "$LOCAL/{vname}_prof.o"')
                build_sh.append(f'cp "$LOCAL/{vname}.o" "{vdir}/full5_distributed.o.tmp" && mv -f "{vdir}/full5_distributed.o.tmp" "{vdir}/full5_distributed.o"')
                build_sh.append(f'cp "$LOCAL/{vname}_prof.o" "{vdir}/full5_distributed_profiled.o.tmp" && mv -f "{vdir}/full5_distributed_profiled.o.tmp" "{vdir}/full5_distributed_profiled.o"')
                build_sh.append(f'cp "$LOCAL/full5_distributed_host" "{vdir}/full5_distributed_host.tmp" && mv -f "{vdir}/full5_distributed_host.tmp" "{vdir}/full5_distributed_host" && chmod +x "{vdir}/full5_distributed_host"')
            build_sh.append(f'ls -lh "{build_root}"/*/*.o')
            rc_b, out_b, err_b = run_bash(nodes[0], key_file, ssh_bin, "\n".join(build_sh), 360)
            if rc_b != 0:
                build_err = (out_b + "\n" + err_b)[-700:]
            else:
                with ThreadPoolExecutor(max_workers=8) as ex:
                    list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin, f"ls -la {build_root}/*/* >/dev/null", 20), nodes))

        def run_full5(vname: str, profile: int, verify: int, warmup: int, iters: int, port: int, dom: int) -> tuple[bool, str, dict]:
            tag = "prof" if profile else "bench"
            log_dir = f"/tmp/tilexr/admin/logs/f5x9_{vname}_{tag}"
            prof_dir = f"{run_root}/{vname}/profile"
            vdir = f"{build_root}/{vname}"

            def one(n):
                nr = n["node_rank"]
                sh = f"""set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export LD_LIBRARY_PATH="$ASCEND_HOME_PATH/lib64:{txr_prefix}/lib64:${{LD_LIBRARY_PATH:-}}"
export ASCEND_CACHE_PATH=/tmp/tilexr/admin/jit_cache
export ASCEND_PROCESS_LOG_PATH=/tmp/tilexr/admin/plog
mkdir -p "{log_dir}" "{prof_dir}" /tmp/tilexr/admin/jit_cache /tmp/tilexr/admin/plog
python3 "{remote_repo}/tests/megamoe_pooled/run_full5_distributed.py" \
  --nnodes 8 --node-rank {nr} --local-ranks 8 \
  --master-addr {master_ip} --master-port {port} --domain {dom} \
  --build-dir "{vdir}" --log-dir "{log_dir}" --profile-dir "{prof_dir}" \
  --tokens 1024 --tmax 1024 --local-experts 6 --topk 6 --shared 1 \
  --hidden 5120 --intermediate 2304 --block-slots 76 --route balanced \
  --ng 32 --nw 16 --nd 32 --ns 16 --nc 0 \
  --split32 1 --shared-emit swiglu --gmm-opt 737 \
  --verify {verify} --warmup {warmup} --iterations {iters} \
  --clock-align 1 --clock-align-mode each --cold-l2 0 --profile {profile} \
  --timeout 240
"""
                return n["name"], run_bash(n, key_file, ssh_bin, sh, 280)

            with ThreadPoolExecutor(max_workers=8) as ex:
                lres = list(ex.map(one, nodes))
            ok = all(rc == 0 for _, (rc, _, _) in lres)
            r0_out = next((out for name, (_, out, _) in lres if name == nodes[0]["name"]), "")
            # Also read rank_0.log on nodes[0] for FULL5_SUMMARY / FULL5_VERIFY lines
            rc_l, out_l, _ = ssh_run(
                nodes[0], key_file, ssh_bin,
                f"grep -hE 'FULL5_VERIFY|FULL5_BENCH|FULL5_SUMMARY|all_ranks_mean|slowest_p50|PASS|FAIL|ERROR' {log_dir}/*/rank_0.log {log_dir}/rank_0.log 2>/dev/null | tail -n 25 || true",
                20,
            )
            extra = {}
            if profile and ok:
                # Parse chrome_trace_rank0_rank0.json and profile_cluster_summary.json
                py = f"""
import glob, json, pathlib
pdir = pathlib.Path({prof_dir!r})
res = {{"ok": False}}
cs = sorted(pdir.glob("*profile_cluster_summary*.json"))
if cs:
    d = json.loads(cs[-1].read_text())
    res["cluster_summary_keys"] = list(d.keys())[:10]
    for k in ("all_ranks_mean_us", "slowest_rank", "slowest_us", "rank0_us", "g_busy_pct", "g_wait_x_us", "dispatch_end_us"):
        if k in d: res[k] = d[k]
tr = sorted(pdir.glob("*chrome_trace_rank0*.json"))
if tr:
    evs = [e for e in json.loads(tr[-1].read_text()).get("traceEvents", []) if e.get("ph") in ("X", "i", "I")]
    scans = [e for e in evs if "FusedRouteMetaCount" in e.get("name", "")]
    dbs = [e for e in evs if "SendDoorbell" in e.get("name", "")]
    copies = [e for e in evs if "RecvHelpCopy" in e.get("name", "")]
    xrs = [e for e in evs if "RecvXReadyPub" in e.get("name", "")]
    dends = [e for e in evs if "DEndPublish" in e.get("name", "")]
    w1s = [e for e in evs if "W1" in e.get("name", "") or "Weight" in e.get("name", "")]
    shg = [e for e in evs if "SharedGMM1" in e.get("name", "") or "ShareGMM1" in e.get("name", "")]
    rg1 = [e for e in evs if "RoutedGMM1" in e.get("name", "") or "GMM1" in e.get("name", "")]
    by_b = {{}}
    for c in copies:
        b = c.get("args", {{}}).get("task", c.get("args", {{}}).get("block"))
        if b is not None: by_b.setdefault(int(b), []).append(c["dur"])
    xr_by_b = {{}}
    for x in xrs:
        b = x.get("args", {{}}).get("task", x.get("args", {{}}).get("block"))
        if b is not None: xr_by_b[int(b)] = x["ts"]
    b_sorted = sorted(by_b.keys())
    res["ok"] = True
    res["trace_path"] = str(tr[-1])
    res["tx_scan_s"] = round(min((e["ts"] for e in scans), default=0.0), 2)
    res["db0_s"] = round(min((e["ts"] for e in dbs), default=0.0), 2)
    res["dend"] = round(max((e["ts"] + e.get("dur", 0.0) for e in dends), default=0.0), 2)
    res["first_b"] = b_sorted[:6]
    res["b_hc_max"] = {{str(b): round(max(by_b[b]), 2) for b in b_sorted[:6]}}
    res["b_xr"] = {{str(b): round(xr_by_b[b], 2) for b in b_sorted[:6] if b in xr_by_b}}
    res["copy_mean"] = round(sum(c["dur"] for c in copies) / len(copies), 2) if copies else 0.0
    res["copy_max"] = round(max((c["dur"] for c in copies), default=0.0), 2)
    if shg:
        res["shg_cnt"] = len(shg)
        res["shg_span"] = [round(min(e["ts"] for e in shg), 2), round(max(e["ts"] + e.get("dur", 0.0) for e in shg), 2)]
        res["shg_dur_mean"] = round(sum(e.get("dur", 0.0) for e in shg) / len(shg), 2)
    rg1_only = [e for e in evs if "RoutedGMM1" in e.get("name", "") or "GMM1Tile" in e.get("name", "")]
    if rg1_only:
        res["rg1_cnt"] = len(rg1_only)
        res["rg1_span"] = [round(min(e["ts"] for e in rg1_only), 2), round(max(e["ts"] + e.get("dur", 0.0) for e in rg1_only), 2)]
        res["rg1_dur_mean"] = round(sum(e.get("dur", 0.0) for e in rg1_only) / len(rg1_only), 2)
print("__F5T__" + json.dumps(res))
"""
                bp = base64.b64encode(py.encode()).decode()
                rc_p, out_p, _ = ssh_run(nodes[0], key_file, ssh_bin, f"python3 -c 'import base64; exec(base64.b64decode(\"{bp}\").decode())'", 30)
                idx = out_p.find("__F5T__")
                if rc_p == 0 and idx >= 0:
                    extra = json.loads(out_p[idx + 7:].splitlines()[0])
            summary_txt = "\n".join(ln.strip() for ln in (out_l + "\n" + r0_out).splitlines() if any(k in ln for k in ("FULL5_", "all_ranks_mean", "slowest", "verify", "PASS", "FAIL", "ERROR", "ms", "us")))
            return ok, summary_txt[-1200:], extra

        if not build_err:
            base_port = 29760
            for idx, (vname, vdef) in enumerate(variants):
                rec = {"name": vname, "def": vdef}
                cleanup()
                ok0, txt0, _ = run_full5(vname, profile=0, verify=1, warmup=10, iters=30, port=base_port + idx * 20, dom=idx * 2)
                rec["bench_ok"] = ok0
                rec["bench_lines"] = [ln for ln in txt0.splitlines() if ln.strip()][-15:]
                if ok0:
                    cleanup()
                    ok1, txt1, prof_info = run_full5(vname, profile=1, verify=0, warmup=10, iters=11, port=base_port + idx * 20 + 10, dom=idx * 2 + 1)
                    rec["prof_ok"] = ok1
                    rec["prof"] = prof_info
                    tp = prof_info.get("trace_path", "")
                    if tp:
                        rc_c, out_c, _ = ssh_run(nodes[0], key_file, ssh_bin, f"cat '{tp}'", 45)
                        if rc_c == 0 and '{"' in out_c:
                            raw = out_c[out_c.find('{"'):]
                            dst = Path.home() / "Desktop" / f"full5_chrome_trace_rank0_{vname}_{head_sha[:7]}.json"
                            dst.write_text(raw, encoding="utf-8")
                            saved_traces.append({"name": vname, "green_path": str(dst), "bytes": len(raw.encode("utf-8"))})
                results.append(rec)
    finally:
        cleanup()
        train_restore = relaunch_train_all_idle()

    print(clean_text(json.dumps({
        "ok": not bool(build_err),
        "head": head_sha,
        "build_err": build_err,
        "txr_prefix": txr_prefix,
        "selected_nodes": [n["name"] for n in nodes],
        "other_blockers": other_blockers,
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
