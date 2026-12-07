#!/usr/bin/env python3
"""CPU-only inspection and preparation on the 141.61.92.x EP64 Pod (never runs NPU workloads)."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import re
import shlex
import time

from ssh_util import load_paramiko, load_pod_credentials

POD92_HOSTS = [
    "141.61.92.183",
    "141.61.92.179",
    "141.61.92.187",
    "141.61.92.191",
    "141.61.92.219",
    "141.61.92.223",
    "141.61.92.227",
    "141.61.92.231",
]
POD92_DATA_HOSTS = [
    "173.27.4.183",
    "173.27.40.179",
    "173.27.4.187",
    "173.27.4.191",
    "173.27.4.219",
    "173.27.4.223",
    "173.27.4.227",
    "173.27.4.231",
]
HANDOVER_DIR = "/var/tmp/megamoe_v43_bundle_d6ecda16"
CONTAINER_NAME = "deepep_test"


def load_root_password():
    base = Path(r"D:\project\moegaMoePod\环境信息")
    candidates = [base / "环境信息.md"] + sorted(p for p in base.rglob("*") if p.is_file() and p.suffix.lower() in (".md", ".txt"))
    seen = set()
    user, password = "root", None
    for path in candidates:
        if not path.is_file() or str(path) in seen:
            continue
        seen.add(str(path))
        raw = path.read_bytes()
        text = None
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            continue
        for line in text.splitlines():
            s = line.strip()
            um = re.match(r"^(?:用户名|用户|账号|帐号|username)\s*[:：=]?\s*(\S+)\s*$", s, re.I)
            pm = re.match(r"^(?:密码|口令|password|passwd)\s*[:：=]?\s*(.+?)\s*$", s, re.I)
            if um:
                user = um.group(1)
            elif pm:
                password = pm.group(1)
            else:
                # Also handle inline "root / xxx" or "密码：xxx" inside markdown tables or prose
                pm2 = re.search(r"(?:密码|口令|password|passwd)\s*[:：=]\s*([^\s|]+)", s, re.I)
                if pm2 and not password:
                    password = pm2.group(1)
        if password:
            break
    if not password:
        raise ValueError("POD92_PASSWORD_NOT_FOUND")
    return user, password


def ssh_connect_host(host, user, password, attempts=3):
    paramiko = load_paramiko()
    last_exc = None
    for attempt in range(1, attempts + 1):
        for use_key in (False, True):
            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            try:
                if use_key:
                    client.connect(host, username=user, look_for_keys=True, allow_agent=True, timeout=10, banner_timeout=15, auth_timeout=25)
                else:
                    client.connect(host, username=user, password=password, look_for_keys=False, allow_agent=False, timeout=10, banner_timeout=15, auth_timeout=40)
                tr = client.get_transport()
                if tr is not None:
                    tr.set_keepalive(15)
                return client
            except Exception as exc:
                client.close()
                last_exc = exc
                if not isinstance(exc, paramiko.AuthenticationException):
                    break
        if attempt < attempts:
            time.sleep(min(6, 2 * attempt))
    raise last_exc


INSPECT_CTRL_PY = r"""
import json, pathlib, re, subprocess, sys

hdir = pathlib.Path(sys.argv[1])

def clean(lines, n=25):
    return [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:180] for l in lines if l.strip()][-n:]

def pick(lines, pat, n=20):
    rx = re.compile(pat, re.I)
    return [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:180] for l in lines if rx.search(l)][-n:]

out = {'exists': hdir.is_dir()}
if hdir.is_dir():
    entries = []
    for p in sorted(hdir.rglob('*')):
        rel = str(p.relative_to(hdir))
        if len(entries) < 80:
            entries.append(rel + ('/' if p.is_dir() else f' ({p.stat().st_size})'))
    out['entries'] = entries

    # Scan all *.log files under handover dir for timeout / 507015 / 137 / killed / error lines
    log_hits = {}
    for lf in sorted(hdir.rglob('*.log')):
        rel = str(lf.relative_to(hdir))
        try:
            lines = lf.read_text(errors='replace').splitlines()
        except Exception:
            continue
        hits = pick(lines, r'timeout|507015|137|killed|oom|error|assert|fail|us\s*\||BS=|exited|prefix=|wait_done=', 12)
        if hits or 'hostssh' in rel or rel.endswith('node00.log') or rel.endswith('node02.log'):
            log_hits[rel] = {
                'lines': len(lines),
                'hits': hits[-10:],
                'tail': clean(lines, 6),
            }
            if len(log_hits) >= 12:
                break
    out['log_hits'] = log_hits

# Check host memory, disk, and recent OOM kills in dmesg
for key, cmd in (
    ('mem_disk', "free -h | sed -n '1,2p'; df -h / /var/tmp /tmp 2>/dev/null | head -n 6"),
    ('dmesg_oom', "dmesg -T 2>/dev/null | grep -iE 'oom|killed process|out of memory' | tail -n 8 || true"),
    ('host_ssh_peers', "for h in 141.61.92.179 141.61.92.187 141.61.92.191 141.61.92.219 141.61.92.223 141.61.92.227 141.61.92.231; do ssh -o BatchMode=yes -o ConnectTimeout=3 $h echo OK >/dev/null 2>&1 && echo $h:OK || echo $h:FAIL; done"),
):
    p = subprocess.run(['bash', '-lc', cmd], capture_output=True, text=True, timeout=20)
    out[key] = clean((p.stdout or '').splitlines(), 10)

print(json.dumps(out, ensure_ascii=False))
"""

CHECK_NODE_PY = r"""
import json, re, subprocess, sys

cname = sys.argv[1]
do_start = sys.argv[2] == '1'

busy = []
for dev in range(8):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)], capture_output=True, text=True, timeout=8)
    if p.returncode != 0 or 'No process in device.' not in p.stdout or re.search(r'Process id\s*:', p.stdout, re.I):
        busy.append(dev)

di = subprocess.run(['docker', 'inspect', '-f', '{{.State.Status}}|{{.Config.Image}}', cname], capture_output=True, text=True, timeout=10)
c_state = di.stdout.strip() if di.returncode == 0 else 'missing'
if do_start and c_state.startswith(('exited', 'created')):
    subprocess.run(['docker', 'start', cname], capture_output=True, text=True, timeout=20)
    di2 = subprocess.run(['docker', 'inspect', '-f', '{{.State.Status}}|{{.Config.Image}}', cname], capture_output=True, text=True, timeout=10)
    c_state = di2.stdout.strip() if di2.returncode == 0 else c_state

# Also check mounts of deepep_test (e.g. /var/tmp or /deepep-test)
mi = subprocess.run(['docker', 'inspect', '-f', '{{range .Mounts}}{{.Source}}->{{.Destination}} {{end}}', cname], capture_output=True, text=True, timeout=10)
mounts = (mi.stdout or '').strip()[:240] if mi.returncode == 0 else ''
print(json.dumps({'busy': busy, 'container': c_state, 'mounts': mounts}))
"""


def check_one_node(idx, hosts, user, password, do_start):
    time.sleep(0.1 * (idx % 4))
    with ssh_connect_host(hosts[idx], user, password, attempts=3) as c:
        cmd = shlex.join(["python3", "-c", CHECK_NODE_PY, CONTAINER_NAME, "1" if do_start else "0"])
        stdin, out, err = c.exec_command(cmd, timeout=35)
        stdin.close()
        raw = out.read(2048).decode("utf-8", "replace").strip()
        rc = out.channel.recv_exit_status()
        return hosts[idx], (json.loads(raw) if rc == 0 and raw else {"err_rc": rc})


READ_V43_FAIL_PY = r"""
import json, pathlib, re, sys

def clean(lines, n=30):
    return [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:180] for l in lines if l.strip()][-n:]

def pick(lines, pat, n=25):
    rx = re.compile(pat, re.I)
    return [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:180] for l in lines if rx.search(l)][:n]

out = {}
# 1. Inspect /home/ep64-megamoe-c01b11/results for recent V4.3 logs
rdir = pathlib.Path('/home/ep64-megamoe-c01b11/results')
if rdir.is_dir():
    recent = sorted(rdir.rglob('*.log'), key=lambda p: p.stat().st_mtime, reverse=True)
    out['recent_logs'] = [str(p.relative_to(rdir)) + f' ({p.stat().st_size})' for p in recent[:30]]
    v43_hits = {}
    for p in recent[:40]:
        rel = str(p.relative_to(rdir))
        try:
            txt = p.read_text(errors='replace').splitlines()
        except Exception:
            continue
        hits = pick(txt, r'peer wait timeout|local wait timeout|507015|prefix=|wait_done=|40b091d|assert|trap|error|runtimeerror', 20)
        if hits:
            v43_hits[rel] = {'lines': len(txt), 'hits': hits}
            if len(v43_hits) >= 8:
                break
    out['v43_hits'] = v43_hits

# 2. Check /home/ep64-megamoe-c01b11/workspace and /home/ep64-megamoe-c01b11/jit
for name, d in (('workspace', '/home/ep64-megamoe-c01b11/workspace'), ('jit', '/home/ep64-megamoe-c01b11/jit')):
    dp = pathlib.Path(d)
    if dp.is_dir():
        out[name] = sorted(x.name for x in dp.iterdir())[:30]

# 3. Read base-timer0-hostssh4.py (launcher reference)
lp = pathlib.Path('/var/tmp/megamoe_v43_bundle_d6ecda16/base-timer0-hostssh4.py')
if lp.is_file():
    out['hostssh4_py'] = lp.read_text(errors='replace')[:7500]

print(json.dumps(out, ensure_ascii=False))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    action = options.get("action", "inspect")
    do_start = bool(options.get("start_containers", False))

    logging.disable(logging.CRITICAL)
    pod_hosts, user, password = load_pod_credentials()
    hosts = options.get("hosts", pod_hosts)

    if action == "read_v43_fail":
        with ssh_connect_host(hosts[0], user, password, attempts=3) as ctrl:
            cmd = shlex.join(["python3", "-c", READ_V43_FAIL_PY])
            stdin, out, err = ctrl.exec_command(cmd, timeout=30)
            stdin.close()
            raw = out.read(32000).decode("utf-8", "replace").strip()
            print(re.sub(r"[<>|&$`]", " ", raw)[:24000])
        return 0

    if action == "inspect":
        with ssh_connect_host(hosts[0], user, password, attempts=3) as ctrl:
            cmd = shlex.join(["python3", "-c", INSPECT_CTRL_PY, HANDOVER_DIR])
            stdin, out, err = ctrl.exec_command(cmd, timeout=45)
            stdin.close()
            ctrl_raw = out.read(32000).decode("utf-8", "replace").strip()
            ctrl_info = json.loads(ctrl_raw) if ctrl_raw else {"empty": True}

        with ThreadPoolExecutor(max_workers=4) as pool:
            nodes = dict(pool.map(lambda i: check_one_node(i, hosts, user, password, do_start), range(len(hosts))))

        res = {"status": "PASS", "npu_work_started": False, "ctrl": ctrl_info, "nodes": nodes}
        payload = re.sub(r"[<>|&$`]", " ", json.dumps(res, ensure_ascii=False))
        print(payload[:24000])
        return 0

    raise ValueError(f"unsupported_action:{action}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "err": type(exc).__name__, "msg": re.sub(r"[<>|&$`'\"]", " ", str(exc))[:300]}))
        raise SystemExit(0)
