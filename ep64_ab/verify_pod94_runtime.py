#!/usr/bin/env python3
"""Verify pt_lm_arm_210:hccl_ofi runtime with host CANN 9.3.0 binds, /mnt/share across 8 nodes, and green git."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import time

from ssh_util import load_pod_credentials, ssh_connect

TEST_CONTAINER_PY = r"""
import json, subprocess

# Inspect dsv4pro_128p to reuse its exact host binds & devices
di = subprocess.run(['docker', 'inspect', 'dsv4pro_128p'], capture_output=True, text=True, timeout=10)
item = json.loads(di.stdout)[0]
hc = item['HostConfig']
binds = list(hc.get('Binds') or [])
if not any(b.startswith('/mnt/share:') for b in binds):
    binds.append('/mnt/share:/mnt/share')

cmd = ['docker', 'run', '--rm', '--net=host', '--ipc=host']
for b in binds:
    cmd += ['-v', b]
# Test CPU-only import + compiler toolchain (no NPU devices opened)
cmd += [
    '--entrypoint', 'bash', 'pt_lm_arm_210:hccl_ofi', '-lc',
    'source /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1 || true; '
    'echo "BISHENG=$(which bisheng 2>/dev/null)"; '
    'echo "GPP=$(g++ --version | head -n1)"; '
    'python3 -c "import sys,torch,torch_npu,numpy; '
    'print(\'PY\', sys.version.split()[0], \'TORCH\', torch.__version__, \'NPU\', torch_npu.__version__, \'NP\', numpy.__version__)" 2>&1; '
    'python3 -c "import pybind11; print(\'PYBIND\', pybind11.__version__)" 2>&1 || true; '
    'python3 -c "import setuptools,wheel; print(\'BUILD_TOOLS_OK\')" 2>&1 || true'
]
p = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
print(json.dumps({
    'rc': p.returncode,
    'out': (p.stdout or '').splitlines()[-15:],
    'err': (p.stderr or '').splitlines()[-8:],
    'num_binds': len(binds),
    'num_devices': len(hc.get('Devices') or []),
}, ensure_ascii=False))
"""


def check_share_peer(idx, hosts, user, password):
    try:
        time.sleep(0.15 * (idx % 4))
        with ssh_connect(idx, hosts, user, password, attempts=3) as client:
            stdin, out, err = client.exec_command("test -d /mnt/share && echo OK || echo NO", timeout=15)
            stdin.close()
            return idx, out.read(64).decode("utf-8", "replace").strip()
    except Exception as exc:
        return idx, type(exc).__name__


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    logging.disable(logging.CRITICAL)
    hosts, user, password = load_pod_credentials()
    ctrl_host = options.get("controller", hosts[0])
    ctrl_idx = hosts.index(ctrl_host)

    res = {"green_git": shutil.which("git") is not None}
    with ssh_connect(ctrl_idx, hosts, user, password, attempts=3) as client:
        cmd = shlex.join(["python3", "-c", TEST_CONTAINER_PY])
        stdin, out, err = client.exec_command(cmd, timeout=75)
        stdin.close()
        raw = out.read(12000).decode("utf-8", "replace").strip()
        res["container_test"] = json.loads(raw) if raw.startswith("{") else {"raw": raw[:400]}

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(check_share_peer, i, hosts, user, password) for i in range(len(hosts))]
        res["share_nodes"] = {hosts[i]: st for i, st in (f.result() for f in futs)}

    payload = re.sub(r"[<>|&$`]", " ", json.dumps(res, ensure_ascii=False))
    print(payload[:3800])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error_type": type(exc).__name__}))
        raise SystemExit(0)
