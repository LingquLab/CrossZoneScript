#!/usr/bin/env python3
"""Read-only SSH login, container, CANN, and 64-card occupancy probe for the 141.61.94.99 Pod."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import re
import shlex
import time

from ssh_util import load_paramiko

ENV_FILE = Path(r"D:\project\moegaMoePod\环境信息\环境信息.md")
IP_PASS_RE = re.compile(r"^(141\.61\.94\.\d+)\s+(\S+)\s*$")

NODE_PROBE_PY = r"""
import json, pathlib, re, subprocess
out = {}
# 1. Hostname, uptime, disk
p = subprocess.run(['sh', '-c', 'hostname; df -h / /tmp /home 2>/dev/null | tail -n +2'], capture_output=True, text=True, timeout=10)
out['host_info'] = [l.strip()[:120] for l in p.stdout.splitlines() if l.strip()][:6]
# 2. NPU occupancy
cards = []
for d in range(8):
    np = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(d)], capture_output=True, text=True, timeout=8)
    if np.returncode != 0:
        cards.append('err')
    elif 'No process in device.' in np.stdout and not re.search(r'Process id\s*:', np.stdout, re.I):
        cards.append('idle')
    else:
        cards.append('busy')
out['cards'] = cards
out['idle_cnt'] = sum(1 for c in cards if c == 'idle')
# 3. Docker containers & images & CANN
dp = subprocess.run(['docker', 'ps', '-a', '--format', '{{.Names}}|{{.Status}}|{{.Image}}'], capture_output=True, text=True, timeout=10)
out['containers'] = [l.strip()[:140] for l in dp.stdout.splitlines() if l.strip()][:10] if dp.returncode == 0 else []
cp = subprocess.run(['sh', '-c', 'ls -ld /usr/local/Ascend/cann* /mnt/share /opt/deepgemm-ep64 /workspace 2>/dev/null'], capture_output=True, text=True, timeout=8)
out['paths'] = [l.strip()[:120] for l in cp.stdout.splitlines() if l.strip()][:10]
print(json.dumps(out, ensure_ascii=False))
"""

CTR_PREFLIGHT_PY = r"""
import json, pathlib, re, subprocess
out = {}
# 1. NPU occupancy
cards = []
for d in range(8):
    np = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(d)], capture_output=True, text=True, timeout=8)
    if np.returncode != 0:
        cards.append('err')
    elif 'No process in device.' in np.stdout and not re.search(r'Process id\s*:', np.stdout, re.I):
        cards.append('idle')
    else:
        cards.append('busy')
out['idle_cnt'] = sum(1 for c in cards if c == 'idle')

# 2. Data-plane IPs on host
ip_p = subprocess.run(['sh', '-c', "ip -4 -o addr show | awk '{print $2, $4}' | grep -v '^lo '"], capture_output=True, text=True, timeout=8)
out['ips'] = [l.strip()[:80] for l in ip_p.stdout.splitlines() if l.strip()][:8]

# 3. Find deepep_test* containers (even if buried below k8s)
dp = subprocess.run(['docker', 'ps', '-a', '--filter', 'name=deepep', '--format', '{{.Names}}|{{.Status}}|{{.Image}}'], capture_output=True, text=True, timeout=10)
out['deepep_ctrs'] = [l.strip()[:140] for l in dp.stdout.splitlines() if l.strip()]

# 4. Inspect deepep_test_zzy if present
cname = 'deepep_test_zzy'
di = subprocess.run(['docker', 'inspect', cname], capture_output=True, text=True, timeout=10)
if di.returncode == 0:
    info = json.loads(di.stdout)[0]
    out['zzy_running'] = info.get('State', {}).get('Running')
    out['zzy_mounts'] = [f"{m.get('Source')}:{m.get('Destination')}" for m in (info.get('Mounts') or [])][:12]
    if out['zzy_running']:
        inner = (
            'echo "CANN:" && ls -ld /usr/local/Ascend/cann* /usr/local/Ascend/ascend-toolkit/latest 2>/dev/null; '
            'echo "ENV:" && ls -d /opt/deepgemm-ep64/etc/worker-env.sh /mnt/share /workspace /usr/include/elfutils/libdwfl.h 2>/dev/null; '
            'echo "PY:" && which python3; ls -d /usr/local/python3.12*/bin/python3 /root/miniconda*/bin/python3 2>/dev/null; '
            'PY=$(command -v /usr/local/python3.12.16/bin/python3 || command -v python3); '
            'source /usr/local/Ascend/cann-9.3.0/set_env.sh 2>/dev/null || source /usr/local/Ascend/cann/set_env.sh 2>/dev/null || true; '
            'echo "IMP:" && "$PY" -c "import torch, torch_npu; print(torch.__version__, torch_npu.__version__)" 2>&1; echo "IMP_RC=$?"; '
            'echo "TOOLS:" && which git g++ ninja cmake bisheng 2>&1'
        )
        ep = subprocess.run(['docker', 'exec', '-i', cname, 'bash', '-c', inner], capture_output=True, text=True, timeout=30)
        out['zzy_inner'] = [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:150] for l in (ep.stdout + '\n' + ep.stderr).splitlines() if l.strip()][:28]
else:
    out['zzy_running'] = None

print(json.dumps(out, ensure_ascii=False))
"""


def parse_9499_hosts():
    raw = ENV_FILE.read_bytes()
    text = None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise RuntimeError("ENV_DECODE_FAIL")
    user = "root"
    entries = []
    in_sec = False
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if "新pod环境1" in s or "141.61.94.99" in s:
            in_sec = True
        elif in_sec and ("pod环境2" in s or "PC16" in s):
            break
        if in_sec:
            um = re.match(r"^(?:用户名|用户)\s*[:：=]?\s*(\S+)$", s)
            if um:
                user = um.group(1)
                continue
            m = IP_PASS_RE.match(s)
            if m:
                entries.append((m.group(1), m.group(2)))
    return user, entries


def probe_one(item):
    idx, host, user, password, script_py = item
    paramiko = load_paramiko()
    t0 = time.monotonic()
    last_err = None
    for attempt in range(1, 3):
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(
                host, username=user, password=password,
                look_for_keys=False, allow_agent=False,
                timeout=10, banner_timeout=15, auth_timeout=20,
            )
            cmd = shlex.join(["python3", "-c", script_py])
            stdin, out, err = client.exec_command(cmd, timeout=45)
            stdin.close()
            raw = out.read(16000).decode("utf-8", "replace").strip()
            rc = out.channel.recv_exit_status()
            client.close()
            if rc == 0 and raw.startswith("{"):
                info = json.loads(raw)
                return {
                    "idx": idx, "host": host, "login": "OK",
                    "elapsed_s": round(time.monotonic() - t0, 2),
                    **info,
                }
            return {
                "idx": idx, "host": host, "login": "OK_PROBE_ERR",
                "rc": rc, "elapsed_s": round(time.monotonic() - t0, 2),
            }
        except Exception as exc:
            client.close()
            last_err = f"{type(exc).__name__}:{str(exc)[:100]}"
            if attempt < 2:
                time.sleep(1)
    return {
        "idx": idx, "host": host, "login": "FAIL",
        "elapsed_s": round(time.monotonic() - t0, 2),
        "err": re.sub(r"[<>|&$`'\"\r\n]+", " ", last_err or "")[:120],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    action = options.get("action", "probe")
    logging.disable(logging.CRITICAL)
    user, entries = parse_9499_hosts()
    script_py = CTR_PREFLIGHT_PY if action == "preflight" else NODE_PROBE_PY
    items = [(i, h, user, pw, script_py) for i, (h, pw) in enumerate(entries)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        nodes = list(pool.map(probe_one, items))
    ok_cnt = sum(1 for n in nodes if n["login"] == "OK")
    total_idle = sum(n.get("idle_cnt", 0) for n in nodes)
    # Check passwordless SSH from node00 to peers in preflight mode
    peer_ssh = None
    if action == "preflight" and entries:
        paramiko = load_paramiko()
        c0 = paramiko.SSHClient()
        c0.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            c0.connect(entries[0][0], username=user, password=entries[0][1], look_for_keys=False, allow_agent=False, timeout=10)
            hosts_only = [h for h, _ in entries]
            chk_py = (
                "import json, subprocess, sys\n"
                "res = {}\n"
                "for h in json.loads(sys.argv[1])[1:]:\n"
                "    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=5', 'root@' + h, 'echo ok'], capture_output=True, text=True, timeout=8)\n"
                "    res[h] = (p.returncode == 0 and 'ok' in p.stdout)\n"
                "print(json.dumps(res))\n"
            )
            stdin, out, err = c0.exec_command(shlex.join(["python3", "-c", chk_py, json.dumps(hosts_only)]), timeout=35)
            stdin.close()
            raw = out.read(4096).decode("utf-8", "replace").strip()
            peer_ssh = json.loads(raw) if raw.startswith("{") else {"raw": raw[:120]}
        finally:
            c0.close()
    res = {
        "status": "PASS",
        "action": action,
        "npu_work_started": False,
        "user": user,
        "host_count": len(entries),
        "login_ok": ok_cnt,
        "total_idle_npus": total_idle,
        "peer_ssh": peer_ssh,
        "nodes": nodes,
    }
    payload = re.sub(r"[<>|&$`]", " ", json.dumps(res, ensure_ascii=False))
    print(payload[:24000])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "err": type(exc).__name__}))
        raise SystemExit(0)
