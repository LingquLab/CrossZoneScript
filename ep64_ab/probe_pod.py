#!/usr/bin/env python3
"""Read-only, WAF-safe probe of a new EP64 Pod (containers, mounts, wrapper, 64-card NPU occupancy)."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import re
import shlex
import time

from ssh_util import load_pod_credentials, ssh_connect

HOST_PROBE_PY = r"""
import json, pathlib, re, subprocess
out = {}
p = subprocess.run(['docker', 'ps', '-a', '--format', '{{.Names}}|{{.Status}}|{{.Image}}'],
                   capture_output=True, text=True, timeout=15)
out['docker_rc'] = p.returncode
out['containers'] = [ln.strip()[:160] for ln in p.stdout.splitlines()[:20]] if p.returncode == 0 else []
# Check running containers for deepgemm / deepep / workspace
running = [ln.split('|')[0] for ln in p.stdout.splitlines() if '|Up ' in ln]
details = {}
for c in running[:8]:
    di = subprocess.run(['docker', 'inspect', c], capture_output=True, text=True, timeout=10)
    mounts = []
    if di.returncode == 0:
        item = json.loads(di.stdout)[0]
        mounts = [f"{m['Source']}:{m['Destination']}" for m in item.get('Mounts', [])][:8]
    chk = subprocess.run(
        ['docker', 'exec', c, 'sh', '-c',
         'ls -d /opt/deepgemm-ep64 /deepep-test /workspace /usr/local/python3.12* 2>/dev/null; '
         'ls /workspace 2>/dev/null | head -n 15; '
         'ls /opt/deepgemm-ep64/etc 2>/dev/null | head -n 10'],
        capture_output=True, text=True, timeout=10
    )
    details[c] = {'mounts': mounts, 'paths': [x.strip()[:120] for x in chk.stdout.splitlines()[:25]]}
out['container_details'] = details
# Also check host-level python / workspace / npu-smi on node 0
cards = []
for dev in range(8):
    np = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)],
                        capture_output=True, text=True, timeout=8)
    if np.returncode != 0:
        cards.append('err')
    elif 'No process in device.' in np.stdout and not re.search(r'Process id\s*:', np.stdout, re.I):
        cards.append('idle')
    else:
        cards.append('busy')
out['node0_cards'] = cards
print(json.dumps(out, ensure_ascii=False))
"""

NPU_PROBE_PY = r"""
import json, re, subprocess
cards = []
for dev in range(8):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)],
                       capture_output=True, text=True, timeout=8)
    if p.returncode != 0:
        cards.append('err')
    elif 'No process in device.' in p.stdout and not re.search(r'Process id\s*:', p.stdout, re.I):
        cards.append('idle')
    else:
        cards.append('busy')
print(json.dumps(cards))
"""


def probe_peer(idx, hosts, user, password):
    try:
        time.sleep(0.2 * (idx % 4))
        with ssh_connect(idx, hosts, user, password, attempts=3) as client:
            cmd = shlex.join(["python3", "-c", NPU_PROBE_PY])
            stdin, out, err = client.exec_command(cmd, timeout=30)
            stdin.close()
            raw = out.read(2048).decode("utf-8", "replace").strip()
            rc = out.channel.recv_exit_status()
            if rc == 0 and raw.startswith("["):
                return {"pod": idx, "host": hosts[idx], "cards": json.loads(raw)}
            return {"pod": idx, "host": hosts[idx], "error": f"rc_{rc}"}
    except Exception as exc:
        return {"pod": idx, "host": hosts[idx], "error": type(exc).__name__}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    logging.disable(logging.CRITICAL)
    hosts, user, password = load_pod_credentials()
    ctrl_host = options.get("controller", hosts[0])
    ctrl_idx = hosts.index(ctrl_host)
    result = {"controller": ctrl_host, "hosts": hosts, "user": user}
    try:
        with ssh_connect(ctrl_idx, hosts, user, password, attempts=3) as client:
            cmd = shlex.join(["python3", "-c", HOST_PROBE_PY])
            stdin, out, err = client.exec_command(cmd, timeout=45)
            stdin.close()
            raw = out.read(12000).decode("utf-8", "replace").strip()
            err_txt = err.read(1024).decode("utf-8", "replace").strip()
            rc = out.channel.recv_exit_status()
            if rc == 0 and raw.startswith("{"):
                result["host_probe"] = json.loads(raw)
            else:
                result["host_probe_err"] = f"rc={rc} {re.sub(r'[^a-zA-Z0-9_.:/-]+', ' ', err_txt)[:200]}"
    except Exception as exc:
        result["ssh_error"] = type(exc).__name__

    if "host_probe" in result:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(probe_peer, i, hosts, user, password) for i in range(len(hosts)) if i != ctrl_idx]
            peers = [f.result() for f in futs]
        result["peers_npu"] = peers

    payload = json.dumps(result, ensure_ascii=False)
    # Strip any WAF-sensitive chars just in case
    payload = re.sub(r"[<>|&$`]", " ", payload)
    print(payload[:3800])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error_type": type(exc).__name__}))
        raise SystemExit(0)
