#!/usr/bin/env python3
"""Read-only inspection of Pod 141.61.94.x megamoe-ep64-bench failure logs and 8-node state."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import re
import shlex

from ssh_util import load_pod_credentials, ssh_connect

SHARE_ROOT = "/mnt/share/megamoe-ep64-bench"
RESULTS_DIR = f"{SHARE_ROOT}/results"
CONTAINER_NAME = "megamoe_ep64_bench"

INSPECT_CTRL_PY = r"""
import json, pathlib, re, sys

results_dir = pathlib.Path(sys.argv[1])
run_tag = sys.argv[2]
out_name = sys.argv[3]

def clean(line):
    s = re.sub(r'[<>|&$`"\'\r\t]+', ' ', line).strip()
    return re.sub(r'\s+', ' ', s)[:180]

out = {}
log_path = results_dir / f'megamoe-ep64-{run_tag}.log'
diag_path = results_dir / f'megamoe-ep64-{run_tag}.diag.json'
out['log_exists'] = log_path.is_file()
out['diag_exists'] = diag_path.is_file()

if log_path.is_file():
    lines = log_path.read_text(errors='replace').splitlines()
    out['log_total_lines'] = len(lines)
    out['log_tail'] = [clean(l) for l in lines[-30:]]
    if not out_name:
        for l in lines:
            s = l.strip()
            if s.startswith(str(results_dir) + '/megamoe_ep'):
                out_name = pathlib.Path(s).name
                break

if out_name:
    od = results_dir / out_name
    out['out_dir'] = str(od)
    if od.is_dir():
        files = sorted(p.name for p in od.iterdir())
        out['out_files'] = files[:40]
        # Check package.log, node*_import.log, node*.log
        log_snips = {}
        for name in files:
            if not name.endswith('.log'):
                continue
            p = od / name
            txt = p.read_text(errors='replace').splitlines()
            if not txt:
                continue
            # Keep non-empty import logs and tail of worker/package logs
            if name == 'package.log' or 'import' in name or len(log_snips) < 6:
                log_snips[name] = [clean(l) for l in txt[-10:]]
        out['logs'] = log_snips
        cs = od / 'code_sync.json'
        if cs.is_file():
            try:
                out['code_sync'] = json.loads(cs.read_text(errors='replace'))
            except Exception:
                out['code_sync'] = 'parse_error'

print(json.dumps(out, ensure_ascii=False))
"""

NODE_STATUS_PY = r"""
import json, re, subprocess, sys

cname = sys.argv[1]
busy = []
for dev in range(8):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)], capture_output=True, text=True, timeout=8)
    if p.returncode != 0 or 'No process in device.' not in p.stdout or re.search(r'Process id\s*:', p.stdout, re.I):
        busy.append(dev)
chk = subprocess.run(['docker', 'inspect', '-f', '{{.State.Running}}', cname], capture_output=True, text=True, timeout=8)
c_running = (chk.returncode == 0 and chk.stdout.strip() == 'true')
ps = subprocess.run(['bash', '-lc', 'pgrep -af "test_mega_moe|run_megamoe_ep64" || true'], capture_output=True, text=True, timeout=8)
procs = [re.sub(r'[<>|&$`"\']+', ' ', l)[:100] for l in (ps.stdout or '').splitlines() if l.strip()][:5]
print(json.dumps({'busy_npus': busy, 'container_running': c_running, 'procs': procs}))
"""


def check_node(idx, hosts, user, password):
    time.sleep(0.1 * (idx % 4))
    with ssh_connect(idx, hosts, user, password, attempts=3) as c:
        cmd = shlex.join(["python3", "-c", NODE_STATUS_PY, CONTAINER_NAME])
        stdin, out, err = c.exec_command(cmd, timeout=30)
        stdin.close()
        raw = out.read(2048).decode("utf-8", "replace").strip()
        rc = out.channel.recv_exit_status()
        if rc != 0 or not raw:
            return hosts[idx], {"err_rc": rc}
        return hosts[idx], json.loads(raw)


import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    logging.disable(logging.CRITICAL)
    hosts, user, password = load_pod_credentials()
    ctrl_host = options.get("controller", hosts[0])
    ctrl_idx = hosts.index(ctrl_host)
    run_tag = options.get("run_tag", "v43-40b091d-t0")
    out_name = options.get("out_name", "")

    with ssh_connect(ctrl_idx, hosts, user, password, attempts=3) as client:
        cmd = shlex.join(["python3", "-c", INSPECT_CTRL_PY, RESULTS_DIR, run_tag, out_name])
        stdin, out, err = client.exec_command(cmd, timeout=30)
        stdin.close()
        ctrl_raw = out.read(32000).decode("utf-8", "replace").strip()
        ctrl_info = json.loads(ctrl_raw) if ctrl_raw else {"empty": True}

    with ThreadPoolExecutor(max_workers=4) as pool:
        node_states = dict(pool.map(lambda i: check_node(i, hosts, user, password), range(len(hosts))))

    result = {
        "status": "PASS",
        "controller": ctrl_host,
        "hosts": hosts,
        "ctrl_info": ctrl_info,
        "node_states": node_states,
    }
    payload = re.sub(r"[<>|&$`]", " ", json.dumps(result, ensure_ascii=False))
    print(payload[:12000])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error_type": type(exc).__name__, "msg": re.sub(r"[<>|&$`'\"]", " ", str(exc))[:300]}))
        raise SystemExit(2)
