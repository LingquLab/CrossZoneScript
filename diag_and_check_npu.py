#!/usr/bin/env python3
"""Fast staged SSH probe and NPU status check for ModelArts workers."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import subprocess
import sys
import time

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers  # noqa: E402

PARSED = {
    "job_id": "4a055577-8d4d-4c2e-a34c-d063605b2f9b",
    "entry": {
        "url": "ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31139",
        "user": "root",
        "host": "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com",
        "port": 31139,
    },
    "key_pair": "public_huabei3_fp8",
    "working_dir": "/home/ma-user/modelarts/user-job-dir",
    "declared_instance_count": 8,
    "worker_count": 8,
    "workers": [
        {"name": "worker-0", "index": 0, "ip": "10.129.106.45"},
        {"name": "worker-1", "index": 1, "ip": "10.129.107.64"},
        {"name": "worker-2", "index": 2, "ip": "10.129.107.153"},
        {"name": "worker-3", "index": 3, "ip": "10.129.108.218"},
        {"name": "worker-4", "index": 4, "ip": "10.129.105.119"},
        {"name": "worker-5", "index": 5, "ip": "10.129.105.85"},
        {"name": "worker-6", "index": 6, "ip": "10.129.105.57"},
        {"name": "worker-7", "index": 7, "ip": "10.129.110.246"},
    ],
}


def sanitize_text(text: str | bytes | None, limit: int = 5000) -> str:
    if text is None:
        return ""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = "".join(ch for ch in text if ch in ("\n", "\t") or ord(ch) >= 0x20)
    if len(cleaned) > limit:
        cleaned = cleaned[:limit] + "\n...[truncated]"
    return cleaned


def locate_key(key_pair: str) -> Path | None:
    home = Path.home()
    dirs = [p for p in (home / ".ssh", home / "Desktop", home / "Downloads", home / "Documents") if p.is_dir()]
    return modelarts_workers.find_private_key(key_pair, dirs)


def fail_json(payload: dict) -> int:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    encoded = text.encode("utf-8")
    if len(encoded) > 2700:
        text = encoded[:2650].decode("utf-8", errors="ignore") + "...[truncated]"
    sys.stderr.write(text + "\n")
    return 1


def pick_ssh_bins() -> list[str]:
    bins: list[str] = []
    win_ssh = Path("C:/Windows/System32/OpenSSH/ssh.exe")
    if win_ssh.is_file():
        bins.append(str(win_ssh))
    found = modelarts_workers.find_openssh_tool("ssh")
    if found and found not in bins:
        bins.append(found)
    return bins or ["ssh"]


def run_entry_cmd(ssh_bin: str, entry: dict, key_file: Path, remote_cmd: str, timeout: int) -> dict:
    cmd = [
        ssh_bin, "-n",
        *modelarts_workers.entry_ssh_base_opts(key_file, entry["port"]),
        f"{entry['user']}@{entry['host']}",
        remote_cmd,
    ]
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return {
            "ok": proc.returncode == 0,
            "rc": proc.returncode,
            "elapsed_s": round(time.monotonic() - t0, 2),
            "stdout": sanitize_text(proc.stdout, 60000),
            "stderr": sanitize_text(proc.stderr, 1500),
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "rc": None,
            "elapsed_s": round(time.monotonic() - t0, 2),
            "stdout": sanitize_text(exc.stdout, 1000),
            "stderr": sanitize_text(exc.stderr, 1000),
            "timed_out": True,
        }


REMOTE_WORKER_SCRIPT = r'''
import concurrent.futures, json, os, socket, subprocess, time

workers = __WORKERS__
t0 = time.monotonic()

self_host_ip = os.environ.get("MA_CURRENT_HOST_IP", "")
self_ip = self_host_ip or os.environ.get("MA_CURRENT_IP", "")
ssh_conn = os.environ.get("SSH_CONNECTION", "").split()
conn_local_ip = ssh_conn[2] if len(ssh_conn) >= 4 else ""
self_port = int(ssh_conn[3]) if len(ssh_conn) >= 4 and ssh_conn[3].isdigit() else None
ma_job_name = os.environ.get("MA_JOB_NAME", "")

cfg_hosts = {}
cur_alias = None
if os.path.isfile("/root/.ssh/config"):
    try:
        with open("/root/.ssh/config", "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split(None, 1)
                if len(parts) != 2:
                    continue
                k, v = parts[0].lower(), parts[1].strip()
                if k == "host":
                    cur_alias = v.split()[0]
                    cfg_hosts.setdefault(cur_alias, {})
                elif cur_alias and k in ("hostname", "port", "user"):
                    cfg_hosts[cur_alias][k] = v
    except OSError:
        pass

vc_hosts = [
    h.strip()
    for h in (os.environ.get("VC_WORKER_HOSTS", "") or os.environ.get("MA_WORKER_HOSTS", "")).split(",")
    if h.strip()
]

known_ports = []
if self_port is not None:
    known_ports.append(self_port)
for info in cfg_hosts.values():
    p_str = str(info.get("port", ""))
    if p_str.isdigit() and int(p_str) not in known_ports:
        known_ports.append(int(p_str))
for dp in (2222, 22):
    if dp not in known_ports:
        known_ports.append(dp)

def banner_ok(host, port, timeout=0.25):
    sock = socket.socket()
    sock.settimeout(timeout)
    try:
        sock.connect((host, port))
        return sock.recv(16).startswith(b"SSH-")
    except OSError:
        return False
    finally:
        sock.close()

def probe_ssh_port(host, start, end):
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
        for result in ex.map(lambda p: p if banner_ok(host, p, 0.15) else None, range(start, end + 1)):
            if result is not None:
                return result
    return None

def candidate_targets(idx, name, page_ip):
    cands = []
    def add(h):
        if h and h not in cands:
            cands.append(h)
    alias = f"ma-w{idx}"
    if alias in cfg_hosts and cfg_hosts[alias].get("hostname"):
        add(cfg_hosts[alias]["hostname"])
    if idx < len(vc_hosts):
        add(vc_hosts[idx])
        try:
            add(socket.gethostbyname(vc_hosts[idx]))
        except OSError:
            pass
    if ma_job_name:
        k8s_dns = f"{ma_job_name}-worker-{idx}.{ma_job_name}"
        try:
            add(socket.gethostbyname(k8s_dns))
        except OSError:
            pass
    if idx == 0 and conn_local_ip:
        add(conn_local_ip)
    add(page_ip)
    return alias if alias in cfg_hosts else None, cands

def resolve_endpoint(idx, name, page_ip):
    alias, cands = candidate_targets(idx, name, page_ip)
    if alias and cfg_hosts[alias].get("hostname") and str(cfg_hosts[alias].get("port", "")).isdigit():
        ch = cfg_hosts[alias]["hostname"]
        pt = int(cfg_hosts[alias]["port"])
        if banner_ok(ch, pt):
            return alias, ch, pt, "ssh_config"
    if page_ip == self_ip and self_port is not None and banner_ok(page_ip, self_port):
        return alias, page_ip, self_port, "SSH_CONNECTION"
    if idx == 0 and conn_local_ip and self_port is not None and banner_ok(conn_local_ip, self_port):
        return alias, conn_local_ip, self_port, "SSH_CONNECTION"
    for ch in cands:
        for pt in known_ports:
            if banner_ok(ch, pt):
                return alias, ch, pt, "direct-port"
    if page_ip:
        pt = probe_ssh_port(page_ip, 30000, 30200)
        if pt is None:
            pt = probe_ssh_port(page_ip, 30201, 31000)
        if pt is not None:
            return alias, page_ip, pt, "banner-probe"
    return alias, None, None, "not-found"

def check_worker(item):
    idx, (name, page_ip) = item
    wt0 = time.monotonic()
    if idx == 0:
        alias, target, port, method = resolve_endpoint(idx, name, page_ip)
        probe_cmd = (
            "echo __MA_INFO__ $(hostname) "
            "$(ip -br -4 addr | awk '/enp|eth0/{print $3; exit}') "
            "$(ls /dev/davinci[0-9]* 2>/dev/null | wc -l); "
            "echo __NPU_BEGIN__; timeout 15 npu-smi info 2>&1; rc=$?; echo __NPU_END__ $rc"
        )
        p = subprocess.run(["bash", "-c", probe_cmd], capture_output=True, text=True, timeout=20)
    else:
        alias, target, port, method = resolve_endpoint(idx, name, page_ip)
        if target is None or port is None:
            return {
                "name": name, "ip": page_ip, "ssh_target": None, "ssh_port": None,
                "alias": alias, "discovery": method, "ok": False,
                "elapsed_s": round(time.monotonic() - wt0, 2),
                "error": "sshd port not found",
            }
        probe_cmd = (
            "echo __MA_INFO__ $(hostname) "
            "$(ip -br -4 addr | awk '/enp|eth0/{print $3; exit}') "
            "$(ls /dev/davinci[0-9]* 2>/dev/null | wc -l); "
            "echo __NPU_BEGIN__; timeout 15 npu-smi info 2>&1; rc=$?; echo __NPU_END__ $rc"
        )
        base_ssh = [
            "ssh", "-n", "-p", str(port),
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            f"root@{target}", probe_cmd,
        ]
        try:
            p = subprocess.run(base_ssh, capture_output=True, text=True, timeout=25)
        except subprocess.TimeoutExpired:
            return {
                "name": name, "ip": page_ip, "ssh_target": target, "ssh_port": port,
                "alias": alias, "discovery": method, "ok": False,
                "elapsed_s": round(time.monotonic() - wt0, 2),
                "error": "worker ssh/npu-smi timeout (25s)",
            }

    lines = p.stdout.splitlines()
    info_lines = [ln for ln in lines if ln.startswith("__MA_INFO__ ")]
    hostname, mgmt_cidr, npu_count = "", target or page_ip, None
    if info_lines:
        pts = info_lines[-1].split()
        hostname = pts[1] if len(pts) > 1 else ""
        mgmt_cidr = pts[2] if len(pts) > 2 else (target or page_ip)
        npu_count = int(pts[3]) if len(pts) > 3 and pts[3].isdigit() else None

    npu_lines = []
    npu_rc = None
    rec = False
    for ln in lines:
        if ln == "__NPU_BEGIN__":
            rec = True
            npu_lines = []
            continue
        if ln.startswith("__NPU_END__ "):
            rec = False
            parts = ln.split()
            npu_rc = int(parts[1]) if len(parts) > 1 and parts[1].lstrip("-").isdigit() else None
            continue
        if rec:
            npu_lines.append(ln)

    ok = bool(info_lines) and npu_rc == 0
    err = ""
    if not ok:
        err = " | ".join(p.stderr.strip().splitlines()[-2:]) or f"ssh_rc={p.returncode}, npu_rc={npu_rc}"
    return {
        "name": name,
        "ip": page_ip,
        "ssh_target": target or conn_local_ip or page_ip,
        "ssh_port": port or self_port,
        "alias": alias,
        "discovery": method if idx != 0 else (method if port else "local-entry"),
        "ok": ok,
        "hostname": hostname,
        "mgmt_cidr": mgmt_cidr,
        "npu_count": npu_count,
        "npu_rc": npu_rc,
        "npu_smi": "\n".join(npu_lines)[:5000],
        "elapsed_s": round(time.monotonic() - wt0, 2),
        "error": err[:200],
    }

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
    results = list(ex.map(check_worker, enumerate(workers)))

shared_nfs = []
df_proc = subprocess.run(["df", "-Th"], capture_output=True, text=True)
for ln in df_proc.stdout.splitlines()[1:]:
    pts = ln.split()
    if len(pts) >= 7 and pts[1] in ("nfs", "nfs4"):
        mnt = pts[6]
        shared_nfs.append({
            "mountpoint": mnt, "fstype": pts[1], "size": pts[2],
            "avail": pts[4], "writable": os.access(mnt, os.W_OK),
        })

payload = {
    "ma_job_name": ma_job_name,
    "self_port": self_port,
    "known_ports": known_ports,
    "cfg_aliases": sorted(cfg_hosts.keys())[:16],
    "shared_nfs_mounts": shared_nfs,
    "worker_count": len(workers),
    "all_ok": bool(results) and all(r.get("ok") for r in results),
    "remote_elapsed_s": round(time.monotonic() - t0, 2),
    "workers": results,
}
print("__MA_JSON__" + json.dumps(payload, ensure_ascii=False))
'''


def main() -> int:
    key_file = locate_key(PARSED["key_pair"])
    if key_file is None:
        return fail_json({"stage": "locate_key", "error": "private key not found", "key_pair": PARSED["key_pair"]})

    entry = PARSED["entry"]
    ssh_bins = pick_ssh_bins()

    # Step 1: fast entry-node connectivity check using ssh -n
    chosen_ssh = None
    probe_attempts = []
    for ssh_bin in ssh_bins:
        res = run_entry_cmd(ssh_bin, entry, key_file, "echo __ENTRY_ALIVE__ $(hostname)", timeout=15)
        probe_attempts.append({
            "bin": Path(ssh_bin).name,
            "ok": res["ok"],
            "rc": res["rc"],
            "elapsed_s": res["elapsed_s"],
            "timed_out": res["timed_out"],
            "stdout_tail": res["stdout"][-160:],
            "stderr_tail": res["stderr"][-300:],
        })
        if res["ok"] and "__ENTRY_ALIVE__" in res["stdout"]:
            chosen_ssh = ssh_bin
            break

    if chosen_ssh is None:
        return fail_json({
            "stage": "entry_alive_check",
            "job_id": PARSED["job_id"],
            "entry_url": entry["url"],
            "key_name": key_file.name,
            "attempts": probe_attempts,
        })

    # Step 2: run self-contained worker discovery + npu-smi info via base64 -c (no stdin pipe)
    worker_pairs = [(w["name"], w["ip"]) for w in PARSED["workers"]]
    script = REMOTE_WORKER_SCRIPT.replace("__WORKERS__", repr(worker_pairs))
    b64 = base64.b64encode(script.encode("utf-8")).decode("ascii")
    remote_cmd = f"python3 -c \"import base64; exec(base64.b64decode('{b64}').decode('utf-8'))\""

    res = run_entry_cmd(chosen_ssh, entry, key_file, remote_cmd, timeout=60)
    json_lines = [ln for ln in res["stdout"].splitlines() if ln.startswith("__MA_JSON__")]
    if not json_lines:
        return fail_json({
            "stage": "remote_worker_probe",
            "job_id": PARSED["job_id"],
            "ssh_bin": Path(chosen_ssh).name,
            "rc": res["rc"],
            "timed_out": res["timed_out"],
            "elapsed_s": res["elapsed_s"],
            "stdout_tail": res["stdout"][-500:],
            "stderr_tail": res["stderr"][-500:],
        })

    data = json.loads(json_lines[-1].removeprefix("__MA_JSON__"))
    data["job_id"] = PARSED["job_id"]
    data["key_name"] = key_file.name
    data["ssh_bin"] = Path(chosen_ssh).name
    data["entry_elapsed_s"] = res["elapsed_s"]

    if data.get("all_ok"):
        out = json.dumps(data, ensure_ascii=False, indent=2)
        if len(out.encode("utf-8")) > 60000:
            for w in data["workers"]:
                w["npu_smi"] = sanitize_text(w.get("npu_smi"), 3000)
            out = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        sys.stdout.write(out + "\n")
        return 0

    compact = {
        "stage": "partial_worker_or_npu_failure",
        "job_id": data["job_id"],
        "ma_job_name": data.get("ma_job_name"),
        "self_port": data.get("self_port"),
        "cfg_aliases": data.get("cfg_aliases"),
        "remote_elapsed_s": data.get("remote_elapsed_s"),
        "shared_nfs": [m.get("mountpoint") for m in (data.get("shared_nfs_mounts") or []) if m.get("writable")],
        "workers": [
            {
                "name": w["name"],
                "ssh": f"{w.get('ssh_target')}:{w.get('ssh_port')}" if w.get("ssh_port") else w.get("ip"),
                "disc": w.get("discovery"),
                "ok": w.get("ok"),
                "host": w.get("hostname"),
                "npu": w.get("npu_count"),
                "npu_rc": w.get("npu_rc"),
                "t": w.get("elapsed_s"),
                "err": w.get("error"),
            }
            for w in data.get("workers", [])
        ],
    }
    return fail_json(compact)


if __name__ == "__main__":
    raise SystemExit(main())
