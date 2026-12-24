#!/usr/bin/env python3
"""Generic read-only cross-superpod cluster and artifact reconnaissance."""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import warnings

CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
MAX_STDERR_BYTES = 2500
SKIP_EXTS = {".pem", ".key", ".pub"}
LOCAL_HASH_SUFFIXES = (".whl", ".tar.gz", ".tar")
REMOTE_HASH_SUFFIXES = (".whl", ".tar.gz")


def _clean_str(value: object, max_chars: int = 400) -> str:
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = CONTROL_CHARS_RE.sub("?", text)
    if len(text) > max_chars:
        text = text[:max_chars] + "...[truncated]"
    return text


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def _check_local_dirs(dirs: list[str]) -> list[dict]:
    results = []
    for raw in dirs:
        p = Path(raw)
        entry: dict = {"path": raw, "exists": p.is_dir(), "files": []}
        if p.is_dir():
            items = sorted(p.iterdir(), key=lambda x: x.name)[:40]
            for item in items:
                if not item.is_file():
                    continue
                lname = item.name.lower()
                if any(lname.endswith(ext) for ext in SKIP_EXTS):
                    continue
                info: dict = {"name": item.name, "size": item.stat().st_size}
                if any(lname.endswith(sfx) for sfx in LOCAL_HASH_SUFFIXES):
                    info["sha256"] = _sha256_file(item)
                entry["files"].append(info)
        results.append(entry)
    return results


def _build_main_probe_script(workers: list[dict], nfs_list_dirs: list[str]) -> str:
    worker_items = [
        (w["name"], w.get("ssh_target") or w["ip"], int(w["ssh_port"]))
        for w in workers
        if w.get("ok") and (w.get("ssh_target") or w.get("ip")) and w.get("ssh_port")
    ]
    return f"""import concurrent.futures, glob, hashlib, json, os, re, shutil, subprocess

worker_items = {worker_items!r}
nfs_list_dirs = {nfs_list_dirs!r}

def run_cmd(argv, timeout=6):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as exc:
        return -1, "", str(exc)

def parse_cann_ver():
    candidates = [
        "/usr/local/Ascend/ascend-toolkit/latest/aarch64-linux/ascend_toolkit_install.info",
        "/usr/local/Ascend/ascend-toolkit/latest/x86_64-linux/ascend_toolkit_install.info",
    ]
    home = os.environ.get("ASCEND_TOOLKIT_HOME")
    if home:
        candidates.insert(0, os.path.join(home, "aarch64-linux", "ascend_toolkit_install.info"))
    for path in candidates:
        if os.path.isfile(path):
            try:
                lines = [ln.strip() for ln in open(path, "r", encoding="utf-8", errors="replace") if ln.strip()]
                ver = next((ln for ln in lines if "version=" in ln.lower()), lines[0] if lines else "")
                return ver[:120]
            except OSError:
                pass
    return None

def parse_sw_stack():
    code = (
        "import json, sys\\n"
        "info = {{'python_ver': sys.version.split()[0], 'torch_ver': None, 'torch_npu_ver': None}}\\n"
        "try:\\n"
        "    import torch; info['torch_ver'] = getattr(torch, '__version__', None)\\n"
        "except Exception as e:\\n"
        "    info['torch_err'] = type(e).__name__\\n"
        "try:\\n"
        "    import torch_npu; info['torch_npu_ver'] = getattr(torch_npu, '__version__', None)\\n"
        "except Exception as e:\\n"
        "    info['torch_npu_err'] = type(e).__name__\\n"
        "print(json.dumps(info))\\n"
    )
    rc, out, _ = run_cmd(["python3", "-c", code], timeout=12)
    data = {{}}
    if rc == 0 and out:
        try:
            data = json.loads(out.splitlines()[-1])
        except ValueError:
            pass
    data["cann_ver"] = parse_cann_ver()
    return data

def parse_rdma_local():
    ibv_dir = "/etc/libibverbs.d"
    ibv_exists = os.path.isdir(ibv_dir)
    ibv_files = sorted(os.listdir(ibv_dir))[:20] if ibv_exists else []
    search_dirs = ["/usr/host-lib64", "/host-lib64", "/usr/lib64", "/usr/local/lib64"]
    for d in (os.environ.get("LD_LIBRARY_PATH") or "").split(":"):
        if d and d not in search_dirs:
            search_dirs.append(d)
    hrn5_libs = []
    seen = set()
    for d in search_dirs:
        if not os.path.isdir(d):
            continue
        try:
            for name in sorted(os.listdir(d)):
                if name.startswith("libhrn5"):
                    full = os.path.join(d, name)
                    if full not in seen:
                        seen.add(full)
                        hrn5_libs.append(full)
        except OSError:
            pass
    ib_root = "/sys/class/infiniband"
    ib_devs = sorted(os.listdir(ib_root))[:32] if os.path.isdir(ib_root) else []
    hccn_ip = None
    hccn_health = None
    if shutil.which("hccn_tool"):
        rc, out, _ = run_cmd(["hccn_tool", "-i", "0", "-ip", "-g"], timeout=5)
        if rc == 0 and out:
            hccn_ip = " | ".join(out.splitlines()[:4])[:200]
        rc, out, _ = run_cmd(["hccn_tool", "-i", "0", "-net_health", "-g"], timeout=5)
        if rc == 0 and out:
            hccn_health = " | ".join(out.splitlines()[:4])[:200]
    return {{
        "ibv_d_exists": ibv_exists,
        "ibv_d_files": ibv_files,
        "libhrn5_paths": hrn5_libs[:20],
        "ib_devs": ib_devs,
        "hccn_dev0_ip": hccn_ip,
        "hccn_dev0_health": hccn_health,
    }}

def parse_ranktable():
    cfg_dir = "/user/config"
    cfg_files = sorted(os.listdir(cfg_dir))[:30] if os.path.isdir(cfg_dir) else []
    env_info = {{
        k: os.environ.get(k)
        for k in ("RANK_TABLE_FILE", "VC_WORKER_NUM", "MA_JOB_NAME", "SUPER_POD_ID")
    }}
    candidates = []
    if env_info.get("RANK_TABLE_FILE"):
        candidates.append(env_info["RANK_TABLE_FILE"])
    candidates.append("/user/config/jobstart_hccl.json")
    rt_path = next((c for c in candidates if c and os.path.isfile(c)), None)
    summary = {{
        "user_config_files": cfg_files,
        "env": env_info,
        "ranktable_path": rt_path,
        "exists": rt_path is not None,
    }}
    if not rt_path:
        return summary
    try:
        data = json.load(open(rt_path, "r", encoding="utf-8", errors="replace"))
    except Exception as exc:
        summary["error"] = str(exc)[:200]
        return summary
    summary["version"] = data.get("version")
    servers = data.get("server_list") or []
    summary["server_count"] = len(servers)
    total_devices = 0
    net_layers = set()
    server_summaries = []
    sp_from_servers = {{}}
    for idx, srv in enumerate(servers):
        devs = srv.get("device") or []
        total_devices += len(devs)
        level_ids = {{}}
        srv_sp = srv.get("super_pod_id")
        if srv_sp is None and devs:
            srv_sp = devs[0].get("super_pod_id")
        for d in devs:
            for lv in d.get("levelList") or []:
                nl = lv.get("net_layer")
                if nl is not None:
                    try:
                        net_layers.add(int(nl))
                    except (TypeError, ValueError):
                        net_layers.add(str(nl))
        if devs:
            for lv in devs[0].get("levelList") or []:
                nl = lv.get("net_layer")
                if nl is not None:
                    level_ids[str(nl)] = lv.get("level_id") or lv.get("id")
        if srv_sp is not None:
            sp_from_servers.setdefault(str(srv_sp), []).append(srv.get("server_id"))
        if idx < 32:
            server_summaries.append({{
                "server_id": srv.get("server_id"),
                "device_count": len(devs),
                "super_pod_id": srv_sp,
                "level_ids": level_ids,
            }})
    sp_list = []
    raw_sp = data.get("super_pod_list") or []
    if raw_sp:
        for sp in raw_sp:
            slist = sp.get("server_list") or []
            sids = [x.get("server_id") if isinstance(x, dict) else x for x in slist]
            sp_list.append({{
                "super_pod_id": sp.get("super_pod_id"),
                "server_count": len(slist),
                "server_ids_sample": sids[:8],
            }})
    elif sp_from_servers:
        for sp_id, sids in sorted(sp_from_servers.items()):
            sp_list.append({{
                "super_pod_id": sp_id,
                "server_count": len(sids),
                "server_ids_sample": sids[:8],
            }})
    summary["total_devices"] = total_devices
    summary["net_layers"] = sorted(net_layers, key=lambda x: (0, x) if isinstance(x, int) else (1, str(x)))
    summary["super_pod_list"] = sp_list
    summary["servers"] = server_summaries
    return summary

def list_nfs():
    out = []
    for d in nfs_list_dirs:
        if os.path.isdir(d):
            try:
                entries = sorted(os.listdir(d))[:30]
            except OSError as exc:
                entries = [f"ERR:{{exc}}"]
            out.append({{"path": d, "exists": True, "entries": entries}})
        else:
            out.append({{"path": d, "exists": False, "entries": []}})
    return out

WORKER_SNIPPET = (
    "import glob, json, os, re, shutil, socket, subprocess\\n"
    "def rc_out(cmd, t=6):\\n"
    "    try:\\n"
    "        p = subprocess.run(cmd, capture_output=True, text=True, timeout=t)\\n"
    "        return p.returncode, (p.stdout or '').strip()\\n"
    "    except Exception:\\n"
    "        return -1, ''\\n"
    "npu_count = len(glob.glob('/dev/davinci[0-9]*'))\\n"
    "busy_npus = set()\\n"
    "busy_pids = set()\\n"
    "rc, smi = rc_out(['npu-smi', 'info'], 8)\\n"
    "if rc == 0 and smi:\\n"
    "    in_proc = False\\n"
    "    for ln in smi.splitlines():\\n"
    "        if 'Process id' in ln:\\n"
    "            in_proc = True\\n"
    "            continue\\n"
    "        if not in_proc:\\n"
    "            continue\\n"
    "        if 'No running processes' in ln:\\n"
    "            break\\n"
    "        s = ln.strip()\\n"
    "        if not s.startswith('|'):\\n"
    "            continue\\n"
    "        cols = [c.strip() for c in s.split('|') if c.strip()]\\n"
    "        if len(cols) >= 2:\\n"
    "            m_npu = re.match(r'^(\\\\d+)\\\\b', cols[0])\\n"
    "            m_pid = re.match(r'^(\\\\d+)\\\\b', cols[1])\\n"
    "            if m_npu and m_pid:\\n"
    "                busy_npus.add(int(m_npu.group(1)))\\n"
    "                busy_pids.add(int(m_pid.group(1)))\\n"
    "ib_root = '/sys/class/infiniband'\\n"
    "ib_devs = sorted(os.listdir(ib_root)) if os.path.isdir(ib_root) else []\\n"
    "hrn5_cnt = sum(1 for x in ib_devs if x.startswith('hrn5_'))\\n"
    "dev0_ip = None\\n"
    "sp_id = None\\n"
    "if shutil.which('hccn_tool'):\\n"
    "    rc, out = rc_out(['hccn_tool', '-i', '0', '-ip', '-g'], 5)\\n"
    "    if rc == 0 and out:\\n"
    "        m = re.search(r'ipaddr[:=\\\\s]+(\\\\d+\\\\.\\\\d+\\\\.\\\\d+\\\\.\\\\d+)', out, re.I)\\n"
    "        dev0_ip = m.group(1) if m else out.splitlines()[0][:80]\\n"
    "    rc, out = rc_out(['hccn_tool', '-i', '0', '-super_pod_info', '-g'], 5)\\n"
    "    if rc == 0 and out:\\n"
    "        m = re.search(r'(?:super_?pod_?id|sp_?id)\\\\D+(\\\\d+)', out, re.I)\\n"
    "        if m: sp_id = m.group(1)\\n"
    "if sp_id is None and shutil.which('npu-smi'):\\n"
    "    rc, out = rc_out(['npu-smi', 'info', '-t', 'sp-info', '-i', '0'], 5)\\n"
    "    if rc == 0 and out:\\n"
    "        m = re.search(r'(?:super\\\\s*pod\\\\s*id|sp\\\\s*id)\\\\D+(\\\\d+)', out, re.I)\\n"
    "        if m: sp_id = m.group(1)\\n"
    "print('__W_JSON__' + json.dumps({{\\n"
    "    'hostname': socket.gethostname(),\\n"
    "    'npu_count': npu_count,\\n"
    "    'busy_pids_count': len(busy_pids),\\n"
    "    'busy_npu_ids': sorted(busy_npus),\\n"
    "    'ib_dev_count': hrn5_cnt or len(ib_devs),\\n"
    "    'dev0_roce_ip': dev0_ip,\\n"
    "    'super_pod_id': sp_id,\\n"
    "}}))\\n"
)

def probe_worker(item):
    name, host, port = item
    cmd = [
        "ssh", "-T", "-p", str(port),
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        f"root@{{host}}", "python3 -",
    ]
    try:
        p = subprocess.run(cmd, input=WORKER_SNIPPET, capture_output=True, text=True, timeout=15)
        lines = [ln for ln in (p.stdout or "").splitlines() if ln.startswith("__W_JSON__")]
        if p.returncode == 0 and lines:
            info = json.loads(lines[-1][len("__W_JSON__"):])
            info.update({{"name": name, "ip": host, "ok": True}})
            return info
        return {{"name": name, "ip": host, "ok": False, "error": (p.stderr or "")[-180:]}}
    except Exception as exc:
        return {{"name": name, "ip": host, "ok": False, "error": str(exc)[:180]}}

with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    w_results = list(ex.map(probe_worker, worker_items))

payload = {{
    "ranktable": parse_ranktable(),
    "worker0_sw": parse_sw_stack(),
    "worker0_rdma": parse_rdma_local(),
    "nfs_dirs": list_nfs(),
    "workers": w_results,
}}
print("__MA_JSON__" + json.dumps(payload, ensure_ascii=True))
"""


def _build_extra_endpoint_script(remote_check_dirs: list[str]) -> str:
    return f"""import glob, hashlib, json, os, re, shutil, socket, subprocess, sys

remote_check_dirs = {remote_check_dirs!r}
hash_suffixes = {REMOTE_HASH_SUFFIXES!r}

def rc_out(cmd, t=6):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=t)
        return p.returncode, (p.stdout or "").strip()
    except Exception:
        return -1, ""

npu_count = len(glob.glob("/dev/davinci[0-9]*"))
busy_npus = set()
rc, smi = rc_out(["npu-smi", "info"], 8)
if rc == 0 and smi:
    in_proc = False
    for ln in smi.splitlines():
        if "Process id" in ln:
            in_proc = True
            continue
        if not in_proc:
            continue
        if "No running processes" in ln:
            break
        s = ln.strip()
        if not s.startswith("|"):
            continue
        cols = [c.strip() for c in s.split("|") if c.strip()]
        if len(cols) >= 2:
            m_npu = re.match(r"^(\\d+)\\b", cols[0])
            m_pid = re.match(r"^(\\d+)\\b", cols[1])
            if m_npu and m_pid:
                busy_npus.add(int(m_npu.group(1)))

busy_list = sorted(busy_npus)
idle_count = max(0, npu_count - len(busy_list))

rc, ip_out = rc_out(["ip", "-br", "-4", "addr"], 5)
mgmt_ips = []
if rc == 0 and ip_out:
    for ln in ip_out.splitlines():
        pts = ln.split()
        if len(pts) >= 3 and pts[0] != "lo":
            mgmt_ips.append(f"{{pts[0]}}:{{pts[2]}}")

sw = {{"python_ver": sys.version.split()[0], "torch_ver": None, "torch_npu_ver": None, "cann_ver": None}}
code = (
    "import json\\n"
    "d={{}}\\n"
    "try:\\n"
    "    import torch; d['torch_ver']=getattr(torch,'__version__',None)\\n"
    "except Exception: pass\\n"
    "try:\\n"
    "    import torch_npu; d['torch_npu_ver']=getattr(torch_npu,'__version__',None)\\n"
    "except Exception: pass\\n"
    "print(json.dumps(d))\\n"
)
rc, out = rc_out(["python3", "-c", code], 12)
if rc == 0 and out:
    try:
        sw.update(json.loads(out.splitlines()[-1]))
    except ValueError:
        pass
for info_p in (
    "/usr/local/Ascend/ascend-toolkit/latest/aarch64-linux/ascend_toolkit_install.info",
    "/usr/local/Ascend/ascend-toolkit/latest/x86_64-linux/ascend_toolkit_install.info",
):
    if os.path.isfile(info_p):
        try:
            lines = [ln.strip() for ln in open(info_p, "r", encoding="utf-8", errors="replace") if ln.strip()]
            sw["cann_ver"] = next((ln for ln in lines if "version=" in ln.lower()), lines[0] if lines else None)
            break
        except OSError:
            pass

ibv_dir = "/etc/libibverbs.d"
ibv_files = sorted(os.listdir(ibv_dir))[:20] if os.path.isdir(ibv_dir) else []
hrn5_libs = []
seen = set()
for d in ["/usr/host-lib64", "/host-lib64", "/usr/lib64", "/usr/local/lib64"] + (os.environ.get("LD_LIBRARY_PATH") or "").split(":"):
    if not d or not os.path.isdir(d):
        continue
    try:
        for name in sorted(os.listdir(d)):
            if name.startswith("libhrn5"):
                full = os.path.join(d, name)
                if full not in seen:
                    seen.add(full)
                    hrn5_libs.append(full)
    except OSError:
        pass
ib_devs = sorted(os.listdir("/sys/class/infiniband"))[:32] if os.path.isdir("/sys/class/infiniband") else []

dev0_ip = None
sp_id = None
if shutil.which("hccn_tool"):
    rc, out = rc_out(["hccn_tool", "-i", "0", "-ip", "-g"], 5)
    if rc == 0 and out:
        m = re.search(r"ipaddr[:=\\s]+(\\d+\\.\\d+\\.\\d+\\.\\d+)", out, re.I)
        dev0_ip = m.group(1) if m else out.splitlines()[0][:80]
    rc, out = rc_out(["hccn_tool", "-i", "0", "-super_pod_info", "-g"], 5)
    if rc == 0 and out:
        m = re.search(r"(?:super_?pod_?id|sp_?id)\\D+(\\d+)", out, re.I)
        if m:
            sp_id = m.group(1)
if sp_id is None and shutil.which("npu-smi"):
    rc, out = rc_out(["npu-smi", "info", "-t", "sp-info", "-i", "0"], 5)
    if rc == 0 and out:
        m = re.search(r"(?:super\\s*pod\\s*id|sp\\s*id)\\D+(\\d+)", out, re.I)
        if m:
            sp_id = m.group(1)

rdirs = []
for d in remote_check_dirs:
    rec = {{"path": d, "exists": os.path.isdir(d), "files": []}}
    if os.path.isdir(d):
        try:
            for name in sorted(os.listdir(d))[:10]:
                fp = os.path.join(d, name)
                if os.path.isfile(fp):
                    finfo = {{"name": name, "size": os.path.getsize(fp)}}
                    lname = name.lower()
                    if any(lname.endswith(s) for s in hash_suffixes):
                        h = hashlib.sha256()
                        with open(fp, "rb") as fh:
                            for ch in iter(lambda: fh.read(1048576), b""):
                                h.update(ch)
                        finfo["sha256"] = h.hexdigest()
                    rec["files"].append(finfo)
                elif os.path.isdir(fp):
                    rec["files"].append({{"name": name + "/", "is_dir": True}})
        except OSError as exc:
            rec["error"] = str(exc)[:120]
    rdirs.append(rec)

out = {{
    "hostname": socket.gethostname(),
    "mgmt_ips": mgmt_ips[:6],
    "npu_count": npu_count,
    "busy_npu_ids": busy_list,
    "idle_npu_count": idle_count,
    "python_ver": sw.get("python_ver"),
    "torch_ver": sw.get("torch_ver"),
    "torch_npu_ver": sw.get("torch_npu_ver"),
    "cann_ver": sw.get("cann_ver"),
    "ibv_d_files": ibv_files,
    "libhrn5_paths": hrn5_libs[:12],
    "ib_devs": ib_devs,
    "dev0_roce_ip": dev0_ip,
    "super_pod_id": sp_id,
    "remote_dirs": rdirs,
}}
print("__RECON_JSON__" + json.dumps(out, ensure_ascii=True))
"""


def _probe_extra_endpoint(ep: dict, key_file: Path, ssh_bin: str, script: str) -> dict:
    label = ep.get("label") or f"{ep.get('host')}:{ep.get('port')}"
    host = ep.get("host")
    port = int(ep.get("port") or 22)
    users = ep.get("users") or ["root"]
    last_err = ""
    for user in users:
        cmd = [
            ssh_bin, "-T",
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=8",
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "-i", str(key_file),
            "-p", str(port),
            f"{user}@{host}",
            "python3 -",
        ]
        try:
            proc = subprocess.run(
                cmd,
                input=script,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
            )
            lines = [ln for ln in (proc.stdout or "").splitlines() if ln.startswith("__RECON_JSON__")]
            if proc.returncode == 0 and lines:
                data = json.loads(lines[-1][len("__RECON_JSON__"):])
                data.update({"label": label, "port": port, "user": user, "ok": True})
                return data
            last_err = _clean_str(proc.stderr or f"rc={proc.returncode}", 200)
        except Exception as exc:
            last_err = _clean_str(f"{type(exc).__name__}: {exc}", 200)
    return {"label": label, "port": port, "ok": False, "error": last_err}


def _emit_error(payload: dict) -> int:
    text = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    if len(text.encode("utf-8")) > MAX_STDERR_BYTES:
        fallback = {"ok": False, "error": _clean_str(payload.get("error") or "failed", 800)}
        text = json.dumps(fallback, ensure_ascii=True, separators=(",", ":"))
    sys.stderr.write(text + "\n")
    sys.stderr.flush()
    return 1


def _run(args: dict) -> int:
    warnings.simplefilter("ignore")
    script_dir = str(Path(__file__).resolve().parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    import modelarts_workers as mw

    local_check_dirs = list(args.get("local_check_dirs") or [])
    extra_endpoints = list(args.get("extra_ssh_endpoints") or [])
    remote_check_dirs = list(args.get("remote_check_dirs") or [])
    nfs_list_dirs = list(args.get("nfs_list_dirs") or [])
    timeout = int(args.get("timeout") or 90)
    port_range = mw.parse_port_range(str(args.get("port_range") or "30000:30200"))
    fallback_end = int(args.get("fallback_port_end") or 31000)

    local_artifacts = _check_local_dirs(local_check_dirs)

    job_text = args.get("job_text")
    if not isinstance(job_text, str) or not job_text.strip():
        return _emit_error({"ok": False, "error": "Missing job_text"})
    parsed = mw.parse_job_text(job_text)
    if not parsed.get("entry"):
        return _emit_error({"ok": False, "error": "Missing ssh:// entry URL"})

    extra_dirs = [Path.home(), Path.home() / ".ssh"]
    for d in args.get("extra_key_dirs") or []:
        if isinstance(d, str) and d.strip():
            extra_dirs.append(Path(d.strip()))
    explicit_key = Path(str(args["key_file"])) if args.get("key_file") else None
    key_file = mw.resolve_key_file(parsed, explicit_key, extra_dirs)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"

    declared = parsed.get("declared_instance_count")
    pasted = parsed.get("workers") or []
    discover_parsed = {**parsed, "workers": []} if (declared is not None and len(pasted) < int(declared)) else parsed
    conn = mw.run_remote(
        discover_parsed,
        key_file=key_file,
        port_range=port_range,
        fallback_end=fallback_end,
        exec_cmd=None,
        selected_workers=None,
        timeout=timeout,
    )
    if len(conn.get("workers") or []) < len(pasted):
        conn = mw.run_remote(
            parsed,
            key_file=key_file,
            port_range=port_range,
            fallback_end=fallback_end,
            exec_cmd=None,
            selected_workers=None,
            timeout=timeout,
        )

    probe_script = _build_main_probe_script(conn.get("workers") or [], nfs_list_dirs)
    main_detail = mw.run_entry_python(parsed["entry"], key_file, probe_script, timeout=timeout, ssh_bin=ssh_bin)

    extra_results = []
    if extra_endpoints:
        ep_script = _build_extra_endpoint_script(remote_check_dirs)
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(extra_endpoints))) as ex:
            extra_results = list(ex.map(lambda ep: _probe_extra_endpoint(ep, key_file, ssh_bin, ep_script), extra_endpoints))

    result = {
        "ok": True,
        "key_name": key_file.name,
        "local_artifacts": local_artifacts,
        "main_cluster": {
            "job_id": parsed.get("job_id"),
            "ma_job_name": conn.get("ma_job_name"),
            "worker_count": conn.get("worker_count"),
            "shared_nfs_mounts": conn.get("shared_nfs_mounts"),
            **main_detail,
        },
        "extra_endpoints": extra_results,
    }
    out = json.dumps(result, ensure_ascii=True, separators=(",", ":"))
    sys.stdout.write(out + "\n")
    sys.stdout.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", required=True, type=Path)
    ns = parser.parse_args(argv)
    try:
        args = json.loads(ns.args_file.read_text(encoding="utf-8-sig"))
        if not isinstance(args, dict):
            return _emit_error({"ok": False, "error": "args file must be a JSON object"})
        return _run(args)
    except SystemExit as exc:
        return 0 if exc.code in (0, None) else _emit_error({"ok": False, "error": _clean_str(exc.code)})
    except Exception as exc:
        return _emit_error({"ok": False, "error_type": type(exc).__name__, "error": _clean_str(exc, 1200)})


if __name__ == "__main__":
    raise SystemExit(main())
