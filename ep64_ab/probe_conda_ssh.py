#!/usr/bin/env python3
"""Read-only probe of host Anaconda3/torch_npu, CANN 9.3.0 bisheng, /mnt/share, and inter-node SSH."""
import argparse
import json
import logging
from pathlib import Path
import re
import shlex

from ssh_util import load_pod_credentials, ssh_connect

PROBE_PY = r"""
import glob, json, os, shlex, subprocess, sys

hosts = json.loads(sys.argv[1])

def run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or '').strip(), (p.stderr or '').strip()
    except Exception as e:
        return -1, '', type(e).__name__

out = {}
py_cands = sorted(glob.glob('/home/Anaconda3/bin/python*') + glob.glob('/home/Anaconda3/envs/*/bin/python*'))
py_cands = [p for p in py_cands if os.path.isfile(p) and os.access(p, os.X_OK) and not p.endswith('-config') and not p.endswith('.sh')]
out['conda_pythons'] = py_cands[:15]

# Check torch_npu with CANN set_env.sh sourced
torch_ok = {}
for p in py_cands[:10]:
    cmd = f'source /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1 || true; {shlex.quote(p)} -c "import sys,torch,torch_npu; print(sys.version.split()[0], torch.__version__, torch_npu.__version__)"'
    rc, s, e = run(['bash', '-lc', cmd], timeout=15)
    if rc == 0:
        torch_ok[p] = s[:120]
out['host_torch_npu'] = torch_ok

# Check bisheng version with set_env.sh
rc, s, _ = run(['bash', '-lc', 'source /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1; which bisheng; bisheng --version | head -n 2'])
out['host_bisheng'] = s[:200] if rc == 0 else ''

# Check liburma on host
out['liburma'] = sorted(glob.glob('/usr/lib64/liburma*') + glob.glob('/usr/local/lib*/liburma*'))[:6]

# Check /mnt/share top entries
out['mnt_share'] = sorted(os.listdir('/mnt/share'))[:25] if os.path.isdir('/mnt/share') else []

# Check /home/hcx or other dirs or existing deepgemm
out['share_deepgemm'] = sorted(glob.glob('/mnt/share/*DeepGEMM*') + glob.glob('/mnt/share/*/*DeepGEMM*') + glob.glob('/mnt/share/*megamoe*'))[:10]

# Check passwordless SSH from node 0 to all 7 peers
ssh_ok = {}
for h in hosts[1:]:
    rc, s, _ = run(['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=5', h, 'hostname'], timeout=10)
    ssh_ok[h] = s if rc == 0 else f'fail_{rc}'
out['peer_ssh'] = ssh_ok

# Check common docker images across all 8 nodes (short names)
rc, s, _ = run(['docker', 'images', '--format', '{{.Repository}}:{{.Tag}}'])
out['node0_imgs'] = s.splitlines()[:12] if rc == 0 else []

print(json.dumps(out, ensure_ascii=False))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    logging.disable(logging.CRITICAL)
    hosts, user, password = load_pod_credentials()
    ctrl_host = options.get("controller", hosts[0])
    ctrl_idx = hosts.index(ctrl_host)
    with ssh_connect(ctrl_idx, hosts, user, password, attempts=3) as client:
        cmd = shlex.join(["python3", "-c", PROBE_PY, json.dumps(hosts)])
        stdin, out, err = client.exec_command(cmd, timeout=60)
        stdin.close()
        raw = out.read(16000).decode("utf-8", "replace").strip()
        payload = re.sub(r"[<>|&$`]", " ", raw)
        print(payload[:3800])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error_type": type(exc).__name__}))
        raise SystemExit(0)
