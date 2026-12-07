#!/usr/bin/env python3
"""Read-only probe of why test_mega_moe workers are stuck (wchan/stack/sockets/plog/ref container HCCL env)."""
import argparse
import json
import logging
from pathlib import Path
import re
import shlex

from ssh_util import load_pod_credentials, ssh_connect

PROBE_PY = r"""
import glob, json, os, pathlib, re, shlex, subprocess, sys

cname = sys.argv[1]
ref_c = sys.argv[2]

def run(cmd, timeout=12):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or '').strip()
    except Exception as e:
        return -1, type(e).__name__

def clean(lines, n=25):
    return [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:160] for l in lines if l.strip()][:n]

# Find one spawn_main worker PID inside container
_, pids_out = run(['docker', 'exec', cname, 'bash', '-lc', 'pgrep -f "multiprocessing.spawn" | head -n 4'])
pids = [p.strip() for p in pids_out.splitlines() if p.strip().isdigit()]
proc_info = {}
if pids:
    pid = pids[0]
    _, wchan = run(['docker', 'exec', cname, 'bash', '-lc', f'cat /proc/{pid}/wchan 2>/dev/null; echo ""; head -n 25 /proc/{pid}/stack 2>/dev/null || true'])
    _, gdb_bt = run(['docker', 'exec', cname, 'bash', '-lc', f'command -v gdb >/dev/null && timeout 8 gdb -batch -ex "bt 15" -p {pid} 2>/dev/null || echo NO_GDB'])
    _, fds = run(['docker', 'exec', cname, 'bash', '-lc', f'ss -tnp 2>/dev/null | grep -E "28361|python3" | head -n 15 || true'])
    proc_info = {'pid': pid, 'wchan_stack': clean(wchan.splitlines(), 15), 'gdb_bt': clean(gdb_bt.splitlines(), 18), 'sockets': clean(fds.splitlines(), 12)}

# Check latest ascend plog errors inside container
_, plog = run(['docker', 'exec', cname, 'bash', '-lc', 'ls -t /root/ascend/log/debug/plog/plog-*.log /var/log/npu/slog/*/*.log 2>/dev/null | head -n 4'])
plog_errs = {}
for f in plog.splitlines()[:2]:
    if f.strip():
        _, lines = run(['docker', 'exec', cname, 'bash', '-lc', f'grep -iE "ERROR|WARN|HCCL|URMA|socket|timeout|connect|ifname" {shlex.quote(f.strip())} | tail -n 12'])
        plog_errs[os.path.basename(f.strip())] = clean(lines.splitlines(), 12)

# Check non-secret network/HCCL/ASCEND env vars of reference container dsv4pro_128p
_, ref_env_raw = run(['docker', 'inspect', '-f', '{{json .Config.Env}}', ref_c])
ref_env = []
try:
    for item in json.loads(ref_env_raw):
        k = item.split('=', 1)[0]
        if any(p in k.upper() for p in ('HCCL', 'GLOO', 'ASCEND', 'NPU', 'URMA', 'UB', 'SOCKET', 'IF_', 'RANK', 'WORLD', 'MASTER', 'NCCL', 'ATB', 'P2P', 'TUNE', 'MEM')):
            if not any(s in k.upper() for s in ('KEY', 'TOKEN', 'SECRET', 'PASS', 'AUTH')):
                ref_env.append(item[:140])
except Exception:
    pass

# Check host network interfaces for 141.61.94.70
_, ifaces = run(['bash', '-lc', 'ip -o -4 addr show | head -n 15'])

print(json.dumps({
    'pids': pids,
    'proc_info': proc_info,
    'plog_errs': plog_errs,
    'ref_env': ref_env[:30],
    'ifaces': clean(ifaces.splitlines(), 12),
}, ensure_ascii=False))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    options = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    logging.disable(logging.CRITICAL)
    hosts, user, password = load_pod_credentials()
    ctrl_idx = hosts.index(options.get("controller", hosts[0]))
    with ssh_connect(ctrl_idx, hosts, user, password, attempts=3) as client:
        cmd = shlex.join(["python3", "-c", PROBE_PY, "megamoe_ep64_bench", "dsv4pro_128p"])
        stdin, out, err = client.exec_command(cmd, timeout=35)
        stdin.close()
        raw = out.read(16000).decode("utf-8", "replace").strip()
        print(re.sub(r"[<>|&$`]", " ", raw)[:10000])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "err": type(exc).__name__}))
        raise SystemExit(0)
