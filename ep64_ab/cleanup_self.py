#!/usr/bin/env python3
"""Safely check and stop only our own dhp-66b9b120 wait_and_run poller on controller host 0."""
import argparse
import json
import logging
from pathlib import Path
import shlex

from ssh_util import load_pod_credentials, ssh_connect

REMOTE_CLEANUP_PY = r"""
import json, os, signal, subprocess, sys, time

marker = sys.argv[1]
container = sys.argv[2]
kill_container_self = sys.argv[3] == '1'
my_pid = os.getpid()

# 1. Check host-level python3 wait_and_run processes belonging strictly to marker
ps = subprocess.run(['ps', '-eo', 'pid,ppid,etime,args'], capture_output=True, text=True, timeout=15)
killed_host = []
for line in ps.stdout.splitlines()[1:]:
    parts = line.strip().split(None, 3)
    if len(parts) < 4:
        continue
    pid = int(parts[0])
    args = parts[3]
    if pid == my_pid:
        continue
    if marker in args and 'cand-t0-auto-bal' in args and 'REMOTE_CLEANUP_PY' not in args:
        try:
            os.kill(pid, signal.SIGTERM)
            killed_host.append({'pid': pid, 'etime': parts[2], 'signal': 'SIGTERM'})
        except ProcessLookupError:
            pass

def list_container_self():
    dps = subprocess.run(
        ['docker', 'exec', container, 'ps', '-eo', 'pid,ppid,etime,args'],
        capture_output=True, text=True, timeout=15,
    )
    rows = []
    if dps.returncode == 0:
        for line in dps.stdout.splitlines()[1:]:
            if marker in line and 'ps -eo' not in line:
                parts = line.strip().split(None, 3)
                if len(parts) >= 4:
                    rows.append({'pid': int(parts[0]), 'ppid': int(parts[1]), 'etime': parts[2], 'args': parts[3][:220]})
    return rows

before_container = list_container_self()
signaled_container = []
if kill_container_self and before_container:
    # Signal run_megamoe_ep64.py first so its SIGTERM handler cleans up all 8 worker nodes gracefully.
    ordered = sorted(before_container, key=lambda r: (0 if 'run_megamoe_ep64.py' in r['args'] else 1, -r['pid']))
    for row in ordered:
        rc = subprocess.run(['docker', 'exec', container, 'kill', '-TERM', str(row['pid'])],
                            capture_output=True, text=True, timeout=10).returncode
        signaled_container.append({'pid': row['pid'], 'rc': rc})
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if not list_container_self():
            break
        time.sleep(1)

after_container = list_container_self()
print(json.dumps({
    'status': 'PASS',
    'marker': marker,
    'killed_host_pollers': killed_host,
    'container_self_before': before_container,
    'signaled_container': signaled_container,
    'container_self_after': after_container,
}, ensure_ascii=False))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    controller = options.get("controller", "141.61.54.180")
    container = options.get("container", "deepep_test")
    marker = options.get("marker", "dhp-66b9b120")
    kill_container_self = bool(options.get("kill_container_self", False))
    assert container == "deepep_test" and marker == "dhp-66b9b120"

    logging.disable(logging.CRITICAL)
    hosts, user, password = load_pod_credentials()
    ctrl_idx = hosts.index(controller)
    with ssh_connect(ctrl_idx, hosts, user, password) as client:
        cmd = shlex.join(["python3", "-c", REMOTE_CLEANUP_PY, marker, container, "1" if kill_container_self else "0"])
        stdin, out, err = client.exec_command(cmd, timeout=60)
        stdin.close()
        raw = out.read(16384)
        errors = err.read(2048)
        rc = out.channel.recv_exit_status()
        assert rc == 0 and not errors
        print(raw.decode("utf-8", "replace").strip())
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error_type": type(exc).__name__}))
        raise SystemExit(2)
