#!/usr/bin/env python3
"""Read-only probe of host CANN, Python, torch_npu, docker images, and inter-node SSH on controller."""
import argparse
import json
import logging
from pathlib import Path
import re
import shlex

from ssh_util import load_pod_credentials, ssh_connect

INSPECT_HOST_PY = r"""
import glob, json, os, pathlib, shutil, subprocess

def run(cmd, timeout=12):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or '').strip(), (p.stderr or '').strip()
    except Exception as e:
        return -1, '', type(e).__name__

out = {}
rc, s, _ = run(['docker', 'images', '--format', '{{.Repository}}:{{.Tag}}|{{.ID}}|{{.Size}}'])
out['docker_images'] = [ln[:120] for ln in s.splitlines()[:20]] if rc == 0 else []

out['ascend_dirs'] = sorted(glob.glob('/usr/local/Ascend/*'))[:15]
out['opt_dirs'] = sorted(glob.glob('/opt/*'))[:20]
out['home_dirs'] = sorted(glob.glob('/root/*'))[:20]
out['data_dirs'] = sorted(glob.glob('/data/*') + glob.glob('/workspace/*') + glob.glob('/var/tmp/*'))[:25]

py_bins = []
for pat in ('/usr/bin/python3*', '/usr/local/bin/python3*', '/usr/local/python*/bin/python3*', '/root/miniconda*/bin/python*', '/root/anaconda*/bin/python*', '/opt/*/bin/python3*'):
    for b in sorted(glob.glob(pat)):
        if os.path.isfile(b) and os.access(b, os.X_OK) and not b.endswith('-config'):
            py_bins.append(b)
out['python_bins'] = list(dict.fromkeys(py_bins))[:15]

# Check which python has torch & torch_npu
py_check = {}
for b in out['python_bins'][:8]:
    rc, s, _ = run([b, '-c', 'import sys; import torch; import torch_npu; print(sys.version.split()[0], torch.__version__, torch_npu.__version__)'], timeout=10)
    if rc == 0:
        py_check[b] = s[:100]
out['torch_npu_pythons'] = py_check

# Check CANN version files
cann_ver = []
for vf in sorted(glob.glob('/usr/local/Ascend/**/version.cfg', recursive=True))[:6]:
    try:
        cann_ver.append(vf + ': ' + pathlib.Path(vf).read_text(errors='ignore').splitlines()[0][:80])
    except Exception:
        pass
out['cann_versions'] = cann_ver

# Check git & bisheng & ssh keys
out['which'] = {k: shutil.which(k) for k in ('git', 'bisheng', 'ccec', 'ascend-dmi', 'hccn_tool', 'npu-smi')}
out['ssh_dir'] = sorted(os.listdir('/root/.ssh')) if os.path.isdir('/root/.ssh') else []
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
        cmd = shlex.join(["python3", "-c", INSPECT_HOST_PY])
        stdin, out, err = client.exec_command(cmd, timeout=45)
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
