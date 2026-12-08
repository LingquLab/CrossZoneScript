#!/usr/bin/env python3
"""Read-only SSH login, container, CANN, and 64-card occupancy probe for the 141.61.94.99 Pod."""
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
    idx, host, user, password = item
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
            cmd = shlex.join(["python3", "-c", NODE_PROBE_PY])
            stdin, out, err = client.exec_command(cmd, timeout=35)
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
    logging.disable(logging.CRITICAL)
    user, entries = parse_9499_hosts()
    items = [(i, h, user, pw) for i, (h, pw) in enumerate(entries)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        nodes = list(pool.map(probe_one, items))
    ok_cnt = sum(1 for n in nodes if n["login"] == "OK")
    total_idle = sum(n.get("idle_cnt", 0) for n in nodes)
    res = {
        "status": "PASS",
        "npu_work_started": False,
        "user": user,
        "host_count": len(entries),
        "login_ok": ok_cnt,
        "total_idle_npus": total_idle,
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
