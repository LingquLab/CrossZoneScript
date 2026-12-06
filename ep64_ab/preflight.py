#!/usr/bin/env python3
"""Read-only EP64 preflight: check deepep_test container, live megamoe procs, and 64-card NPU occupancy."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import shlex
import time

from ssh_util import load_pod_credentials, ssh_connect

NPU_PROBE_PY = r"""
import json, re, subprocess
from concurrent.futures import ThreadPoolExecutor

def check(dev):
    try:
        p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)],
                           capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return 'unknown'
    target = re.search(r'^\s*NPU ID\s*:\s*' + str(dev) + r'[ \t]*$', p.stdout, re.M)
    if p.returncode or p.stderr or not target:
        return 'unknown'
    empty = 'No process in device.' in p.stdout
    found = bool(re.search(r'Process id\s*:', p.stdout, re.I))
    return 'idle' if empty and not found else ('busy' if found and not empty else 'unknown')

with ThreadPoolExecutor(max_workers=4) as pool:
    print(json.dumps(list(pool.map(check, range(8)))))
"""

CONTROLLER_PROBE_PY = r"""
import json, pathlib, subprocess, sys

container = sys.argv[1]
p = subprocess.run(['docker', 'inspect', container], capture_output=True, text=True, timeout=15)
assert p.returncode == 0, 'docker_inspect_failed'
item = json.loads(p.stdout)[0]
running = bool(item['State']['Running'])
mounts = [
    {'source': m['Source'], 'destination': m['Destination'], 'rw': m['RW']}
    for m in item.get('Mounts', [])
    if m['Destination'] in ('/deepep-test', '/workspace')
]

inner = r'''
import json, pathlib, shutil, subprocess
report = {
    'wrapper_exists': pathlib.Path('/opt/deepgemm-ep64/bin/python3').is_file(),
    'worker_env_exists': pathlib.Path('/opt/deepgemm-ep64/etc/worker-env.sh').is_file(),
    'python312_exists': pathlib.Path('/usr/local/python3.12.13/bin/python3.12').is_file(),
    'git_exists': shutil.which('git') is not None,
    'msprof_exists': shutil.which('msprof') is not None,
    'results_dir_exists': pathlib.Path('/deepep-test/megamoe-ep64-results').is_dir(),
}
ps = subprocess.run(['ps', '-eo', 'pid,ppid,etime,stat,comm,args'], capture_output=True, text=True, timeout=10)
live = []
defunct_count = 0
if ps.returncode == 0:
    for line in ps.stdout.splitlines()[1:]:
        if any(k in line for k in ('megamoe', 'test_mega_moe', 'deepgemm-ep64', 'msprof')) and 'ps -eo' not in line:
            if '<defunct>' in line or ' Z ' in line or ' Z+' in line:
                defunct_count += 1
            else:
                live.append(line.strip()[:180])
report['live_megamoe_procs'] = live[:20]
report['defunct_msprof_count'] = defunct_count
print(json.dumps(report))
'''

p2 = subprocess.run(['docker', 'exec', container, '/usr/bin/python3', '-c', inner],
                    capture_output=True, text=True, timeout=30)
assert p2.returncode == 0 and not p2.stderr, f'docker_exec_failed:{p2.returncode}'
report = json.loads(p2.stdout)
report['container_running'] = running
report['mounts'] = mounts
print(json.dumps(report))
"""


def probe_npu_on_client(client, index, host):
    row = {"pod": index, "host": host, "cards": ["unknown"] * 8}
    cmd = shlex.join(["timeout", "-k", "3", "22", "python3", "-c", NPU_PROBE_PY])
    stdin, out, err = client.exec_command(cmd, timeout=30)
    stdin.close()
    raw, errors = out.read(4096), err.read(2048)
    if errors or out.channel.recv_exit_status() != 0:
        row["error"] = "probe_failed"
        return row
    cards = json.loads(raw)
    if len(cards) == 8 and all(c in ("idle", "busy", "unknown") for c in cards):
        row["cards"] = cards
    else:
        row["error"] = "invalid_cards"
    return row


def probe_npu(index, hosts, user, password):
    row = {"pod": index, "host": hosts[index], "cards": ["unknown"] * 8}
    try:
        time.sleep(0.3 * (index % 3))
        with ssh_connect(index, hosts, user, password) as client:
            return probe_npu_on_client(client, index, hosts[index])
    except Exception as exc:
        row["error"] = type(exc).__name__
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    controller = options.get("controller", "141.61.54.180")
    container = options.get("container", "deepep_test")
    skip_npu_if_live = bool(options.get("skip_npu_if_live", True))
    assert container == "deepep_test"

    logging.disable(logging.CRITICAL)
    hosts, user, password = load_pod_credentials()
    if controller not in hosts:
        print(json.dumps({"status": "BLOCKED", "reason": "CONTROLLER_NOT_IN_INVENTORY", "npu_work_started": False}))
        return 2
    ctrl_idx = hosts.index(controller)

    with ssh_connect(ctrl_idx, hosts, user, password) as client:
        cmd = shlex.join(["timeout", "-k", "3", "60", "python3", "-c", CONTROLLER_PROBE_PY, container])
        stdin, out, err = client.exec_command(cmd, timeout=75)
        stdin.close()
        raw, errors = out.read(32768), err.read(4096)
        rc = out.channel.recv_exit_status()
        if rc != 0 or errors:
            print(json.dumps({"status": "FAIL", "stage": "controller_probe", "rc": rc, "npu_work_started": False}))
            return 2
        ctrl_report = json.loads(raw)

        live_procs = ctrl_report.get("live_megamoe_procs") or []
        if live_procs and skip_npu_if_live:
            print(json.dumps({
                "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "controller": controller,
                "controller_index": ctrl_idx,
                "cluster_ready": False,
                "reason": "LIVE_MEGAMOE_PROC_ACTIVE",
                "container": ctrl_report,
                "npu_work_started": False,
            }, ensure_ascii=False))
            return 0

        ctrl_pod_row = probe_npu_on_client(client, ctrl_idx, hosts[ctrl_idx])

    other_indices = [i for i in range(8) if i != ctrl_idx]
    with ThreadPoolExecutor(max_workers=2) as pool:
        other_rows = list(pool.map(lambda i: probe_npu(i, hosts, user, password), other_indices))

    pods = sorted([ctrl_pod_row, *other_rows], key=lambda r: r["pod"])
    counts = Counter(c for r in pods for c in r["cards"])
    ready = (counts["idle"] == 64 and counts["busy"] == 0 and counts["unknown"] == 0 and not live_procs)
    summary = {
        "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "controller": controller,
        "controller_index": ctrl_idx,
        "cluster_ready": ready,
        "container": ctrl_report,
        "npu_counts": {k: counts[k] for k in ("idle", "busy", "unknown")},
        "pods": pods,
        "npu_work_started": False,
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error_type": type(exc).__name__, "npu_work_started": False}))
        raise SystemExit(2)
