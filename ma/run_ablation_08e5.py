#!/usr/bin/env python3
"""Controlled 4-way single-operator 64P Dispatch ablation on ModelArts job 08e534e0 (commit 03a26b1):
  A (a_base_91cbc07):      PREISSUE=0, BACKOFF=0,  BAR5_MASK=0   (91cbc07 baseline)
  B (b_plus_5b4c4a4):      PREISSUE=0, BACKOFF=64, BAR5_MASK=15  (+5b4c4a4 barrier_5 throttle)
  C (c_plus_6f4114f):      PREISSUE=1, BACKOFF=64, BAR5_MASK=15  (+5b4c4a4 + 6f4114f default)
  D (d_6f4114f_nobackoff): PREISSUE=1, BACKOFF=0,  BAR5_MASK=15  (+6f4114f, 0-backoff + 16-iter bar5)
Also runs hot_expert (20i) on A and C. Auto-detects NFS mount / TileXR SDK / repo, picks 4 idle/train.py
nodes from first-8 (worker-0..7) and 4 from last-8 (worker-8..15), kills train.py on selected nodes if
present, and restores 1 train.py per idle card afterwards if train.py exists."""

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
08e534e0-0b5b-4112-a70a-ceed43014e2c
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:30343
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
worker-0: 12.16.21.20
worker-1: 12.16.37.33
worker-2: 12.16.10.181
worker-3: 12.16.61.118
worker-4: 12.16.55.198
worker-5: 12.16.2.166
worker-6: 12.16.52.184
worker-7: 12.16.6.188
worker-8: 12.16.53.112
worker-9: 12.16.41.205
worker-10: 12.16.23.202
worker-11: 12.16.47.77
worker-12: 12.16.38.48
worker-13: 12.16.43.12
worker-14: 12.16.57.183
worker-15: 12.16.37.229
"""

ALL_WORKERS = [f"worker-{i}" for i in range(16)]
ENTRY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = 30343
KEY_PAIR = "public_huabei3_fp8"
REPO_URL = "https://github.com/LingquLab/DeepGEMM-Ascend.git"
BRANCH = "codex/megamoe-pooled-dispatch-32core"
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
ip_out = subprocess.run("hostname -I", shell=True, capture_output=True, text=True, timeout=5).stdout.strip().split()
print("__P__" + json.dumps({
    "host": os.uname().nodename,
    "host_ip": ip_out[0] if ip_out else "",
    "npus": len(glob.glob("/dev/davinci[0-9]*")),
    "idle_ok": len(blocking) == 0,
    "has_train": len(train_cmds) > 0,
    "train_sample": train_cmds[0] if train_cmds else None,
    "disk_train": disk_trains[-1] if disk_trains else "",
    "proc_cnt": len(all_procs),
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
        f"{nfs_root}/tilexr/workspaces/admin/installs/tilexr-rx64p",
        *sorted(glob.glob(f"{nfs_root}/tilexr/workspaces/*/installs/*")),
        *sorted(glob.glob(f"{nfs_root}/tilexr/installs/*")),
        *sorted(glob.glob(f"{nfs_root}/tilexr/shared/*")),
    ):
        if (os.path.isdir(f"{cand}/include/tilexr") or os.path.isdir(f"{cand}/lib64")) and cand not in txr_candidates:
            txr_candidates.append(cand)
repo_dir = f"{nfs_root}/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-split32" if nfs_root else ""
repo_exists = bool(repo_dir and os.path.isfile(f"{repo_dir}/tests/megamoe_pooled/dispatch_snapshot.asc"))
top_entries = sorted(os.listdir(nfs_root))[:25] if nfs_root and os.path.isdir(nfs_root) else []
print("__E__" + json.dumps({
    "nfs_mounts": nfs_mounts,
    "nfs_root": nfs_root,
    "top_entries": top_entries,
    "txr_candidates": txr_candidates[:8],
    "repo_dir": repo_dir,
    "repo_exists": repo_exists,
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

    FIRST8_PREF = ["worker-0", "worker-1", "worker-2", "worker-3", "worker-4", "worker-5", "worker-6", "worker-7"]
    LAST8_PREF  = ["worker-8", "worker-9", "worker-10", "worker-11", "worker-12", "worker-13", "worker-14", "worker-15"]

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
    while (len(sel_g0) < 4 or len(sel_g1) < 4) and (time.monotonic() - t_poll0) < 120.0:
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

    nodes = []
    for idx, src_n in enumerate(selected_nodes):
        nd = dict(src_n)
        nd["node_rank"] = idx
        nodes.append(nd)
    master_ip = nodes[0].get("host_ip") or nodes[0]["ip"]

    # Detect NFS mount, TileXR SDK prefix, and repo on nodes[0]
    b_env = base64.b64encode(ENV_DETECT_PY.encode("utf-8")).decode("ascii")
    rc_e, out_e, err_e = ssh_run(nodes[0], key_file, ssh_bin, f"python3 -c 'import base64; exec(base64.b64decode(\"{b_env}\").decode())'", 45)
    e_idx = out_e.find("__E__")
    env_info = json.loads(out_e[e_idx + 5:].splitlines()[0]) if (rc_e == 0 and e_idx >= 0) else {"ok": False, "rc": rc_e, "err": err_e[:200]}

    nfs_root = env_info.get("nfs_root", "")
    txr_cands = env_info.get("txr_candidates", [])
    if not nfs_root or not txr_cands:
        print(clean_text(json.dumps({
            "ok": False, "stage": "env_detect_missing_nfs_or_tilexr",
            "env_info": env_info,
            "selected_nodes": [{"name": n["name"], "host": n.get("host"), "ip": n["ip"], "host_ip": n.get("host_ip"), "port": n["port"]} for n in nodes],
            "unreachable_nodes": unreachable_names,
        }, ensure_ascii=False, indent=2)))
        return 0

    txr_prefix = txr_cands[0]
    remote_repo = f"{nfs_root}/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-split32"
    build_dir = f"{nfs_root}/tilexr/workspaces/admin/builds/ablation-08e5"
    run_root = f"{nfs_root}/tilexr/workspaces/admin/runs/ablation_08e5"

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

    killed_train_nodes = [n["name"] for n in selected_nodes if n.get("has_train")]
    if killed_train_nodes:
        def kill_train(n):
            if not n.get("has_train"):
                return
            ssh_run(n, key_file, ssh_bin, "pkill -9 -f 'train\\.py' >/dev/null 2>&1 || true", 20)
        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(kill_train, selected_nodes))
        time.sleep(2.0)

    def cleanup():
        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin, "pkill -9 -f dispatch_multirank_host >/dev/null 2>&1 || true", 20), nodes))

    def relaunch_train_all_idle() -> dict:
        if not train_cfg["script"]:
            return {"ok": True, "skipped": "no_train_script_found"}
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
        tmp_dir = Path(tempfile.mkdtemp(prefix="dg_08e5_abl_"))
        try:
            repo_dir = tmp_dir / "repo"
            subprocess.run(
                ["git", "clone", "--quiet", "--depth", "5", "--branch", BRANCH, REPO_URL, str(repo_dir)],
                check=True, capture_output=True, text=True, timeout=90,
            )
            head_sha = subprocess.check_output(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], text=True).strip()
            # Use nodes[1] (ProxyCommand, banner-free) for binary stdin uploads to shared NFS
            upload_node = nodes[1] if len(nodes) > 1 else nodes[0]
            base = ssh_base_args(upload_node, key_file, ssh_bin)
            if not env_info.get("repo_exists"):
                # Upload full repo tarball via stdin streaming (banner-safe)
                buf = io.BytesIO()
                with tarfile.open(fileobj=buf, mode="w:gz") as tf:
                    for item in repo_dir.iterdir():
                        if item.name in (".git", "__pycache__", "build", "dist"):
                            continue
                        tf.add(item, arcname=item.name)
                tar_bytes = buf.getvalue()
                p = subprocess.run(
                    [*base, f"mkdir -p '{remote_repo}.tmp' && tar -xzf - -C '{remote_repo}.tmp' && rm -rf '{remote_repo}' && mv '{remote_repo}.tmp' '{remote_repo}'"],
                    input=tar_bytes, capture_output=True, timeout=180,
                )
                if p.returncode != 0:
                    build_err = f"upload_repo rc={p.returncode} {p.stderr.decode('utf-8','replace')[-200:]}"
            else:
                for rel in REMOTE_FILES:
                    blob = (repo_dir / rel).read_bytes()
                    dst = f"{remote_repo}/{rel}"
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
                "LOCAL_BUILD=/tmp/tilexr/admin/build-abl-08e5",
                f'mkdir -p "$LOCAL_BUILD" "{build_dir}"',
                f'cd "{remote_repo}"',
                "export CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts",
                'pids=()',
            ]
            for vname, vdefs in variants:
                build_lines.append(
                    f'( bisheng -O2 --npu-arch=dav-3510 --cce-aicore-only '
                    f'-mllvm -enable-hiipu-vf-loop-unroll -mllvm -cce-aicore-dcpreload-args=false '
                    f'-Wno-deprecated-declarations -std=c++20 {vdefs} '
                    f'-Ideep_gemm/include -I"$ASCEND_HOME_PATH/include" '
                    f'-I"$ASCEND_HOME_PATH/aarch64-linux/asc/include/adv_api" -I"{txr_prefix}/include" '
                    f'-c tests/megamoe_pooled/dispatch_snapshot.asc -o "$LOCAL_BUILD/{vname}.rel.o" && '
                    f'ld.lld -m aicorelinux -Ttext 0 --no-mmap-output-file '
                    f'"$LOCAL_BUILD/{vname}.rel.o" -o "$LOCAL_BUILD/{vname}.o" && '
                    f'cp "$LOCAL_BUILD/{vname}.o" "{build_dir}/{vname}.o.tmp.$$" && '
                    f'mv -f "{build_dir}/{vname}.o.tmp.$$" "{build_dir}/{vname}.o" ) & pids+=($!)'
                )
            build_lines.append(
                f'( /usr/bin/g++ -O2 -std=c++20 -pthread '
                f'-Ideep_gemm/include -I"$ASCEND_HOME_PATH/include" '
                f'-L"$ASCEND_HOME_PATH/lib64" -Wl,-rpath,"$ASCEND_HOME_PATH/lib64" '
                f'-Wl,-rpath-link,"$ASCEND_HOME_PATH/lib64" -Wl,--allow-shlib-undefined '
                f'tests/megamoe_pooled/dispatch_multirank_host.cpp '
                f'-lascendcl -lhccl -lhcomm -lc_sec -ldl -o "$LOCAL_BUILD/dispatch_multirank_host" && '
                f'cp "$LOCAL_BUILD/dispatch_multirank_host" "{build_dir}/dispatch_multirank_host.tmp.$$" && '
                f'mv -f "{build_dir}/dispatch_multirank_host.tmp.$$" "{build_dir}/dispatch_multirank_host" && '
                f'chmod +x "{build_dir}/dispatch_multirank_host" ) & pids+=($!)'
            )
            build_lines.append('for pid in "${pids[@]}"; do wait "$pid"; done')
            build_lines.append(f'ls -lh "{build_dir}"/*.o "{build_dir}/dispatch_multirank_host"')
            rc_b, out_b, err_b = run_bash(nodes[0], key_file, ssh_bin, "\n".join(build_lines), 300)
            if rc_b != 0:
                build_err = (out_b + "\n" + err_b)[-600:]
            else:
                with ThreadPoolExecutor(max_workers=8) as ex:
                    list(ex.map(lambda n: ssh_run(n, key_file, ssh_bin, f"ls -la {build_dir}/a_base_91cbc07.o {build_dir}/c_plus_6f4114f.o {build_dir}/dispatch_multirank_host >/dev/null", 20), nodes))

        def launch(cname: str, obj_name: str, dist_args: str, phase: str, iters: int, port: int, dom: int) -> tuple[bool, list[str], list[str]]:
            trace_dir = f"{run_root}/{cname}"
            log_dir = f"/tmp/tilexr/admin/logs/abl08e5_{cname}_{phase}"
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
export LD_LIBRARY_PATH="$ASCEND_HOME_PATH/lib64:{txr_prefix}/lib64:${{LD_LIBRARY_PATH:-}}"
export ASCEND_CACHE_PATH=/tmp/tilexr/admin/jit_cache
export ASCEND_PROCESS_LOG_PATH=/tmp/tilexr/admin/plog
mkdir -p "{log_dir}" "{trace_dir}" /tmp/tilexr/admin/jit_cache /tmp/tilexr/admin/plog
pids=()
for d in 0 1 2 3 4 5 6 7; do
  r=$(( {nr} * 8 + d ))
  "{build_dir}/dispatch_multirank_host" \
    "{build_dir}/{obj_name}.o" \
    {master_ip} {port} 64 "$r" "$d" 32 1024 \
    --backend urma --intra-node urma \
    --tilexr-prefix "{txr_prefix}" \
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
            tp = f"{run_root}/{cname}/T1024_rank0000_trace.json"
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
                            tp = f"{run_root}/{cname}/T1024_rank0000_trace.json"
                            rc_c, out_c, _ = ssh_run(nodes[0], key_file, ssh_bin, f"cat '{tp}'", 30)
                            if rc_c == 0 and '{"' in out_c:
                                raw = out_c[out_c.find('{"'):]
                                dst = Path.home() / "Desktop" / f"T1024_rank0000_trace_08e5_{cname}_{head_sha[:7]}.json"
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
        "env_info": env_info,
        "txr_prefix": txr_prefix,
        "selected_nodes": [{"name": n["name"], "host": n.get("host"), "ip": n["ip"], "host_ip": n.get("host_ip"), "port": n["port"]} for n in nodes],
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
