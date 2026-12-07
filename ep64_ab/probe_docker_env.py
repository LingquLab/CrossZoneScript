#!/usr/bin/env python3
"""Read-only probe of common docker images across 8 nodes, torch_npu/compiler inside images, and git reachability."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import re
import shlex
import time

from ssh_util import load_pod_credentials, ssh_connect

PROBE_NODE0_PY = r"""
import json, os, pathlib, subprocess

def run(cmd, timeout=25):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or '').strip(), (p.stderr or '').strip()
    except Exception as e:
        return -1, '', type(e).__name__

out = {}
# 1. Inspect dsv4pro_128p & ylf_step5 binds/devices/env
for cname in ('dsv4pro_128p', 'ylf_step5'):
    rc, s, _ = run(['docker', 'inspect', cname])
    if rc == 0:
        item = json.loads(s)[0]
        hc = item.get('HostConfig', {})
        out[f'c_{cname}'] = {
            'image': item.get('Config', {}).get('Image', '')[:110],
            'binds': (hc.get('Binds') or [])[:18],
            'devices': [d.get('PathOnHost') for d in (hc.get('Devices') or [])][:12],
            'priv': hc.get('Privileged'),
            'net': hc.get('NetworkMode'),
            'ipc': hc.get('IpcMode'),
        }

# 2. Check git reachability & proxy env on node 0
out['proxy_env'] = {k: v for k, v in os.environ.items() if 'proxy' in k.lower()}
rc, s, e = run(['bash', '-lc', 'GIT_TERMINAL_PROMPT=0 git ls-remote --heads https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git codex/combine-sentinel-polling'], timeout=20)
out['github_direct'] = {'rc': rc, 'out': s[:120], 'err': e[:120]}

# 3. Check python/torch/torch_npu/g++/cmake inside candidate images (CPU-only --rm)
cands = [
    'harbor.computing.lab.rnd.huawei.com/hisecr/vllm-ascend:nightly-ci-main-a5-openeuler-cann9.3.0_20261113161300-20261120-r129',
    'pt_lm_arm_210:hccl_ofi',
    'pt_lm_arm_210:autotest',
]
img_checks = {}
for img in cands:
    rc, s, e = run([
        'docker', 'run', '--rm', '--entrypoint', 'bash', img, '-lc',
        'which python3 python g++ cmake ninja git 2>&1; '
        'python3 -c "import sys,torch,torch_npu; print(sys.executable, sys.version.split()[0], torch.__version__, torch_npu.__version__)" 2>&1 || true; '
        'ls -d /usr/local/Ascend/cann* /usr/local/Ascend/ascend-toolkit* 2>&1 || true'
    ], timeout=30)
    img_checks[img.split('/')[-1][:45]] = {'rc': rc, 'out': s.replace('\n', ' | ')[:350]}
out['img_checks'] = img_checks
print(json.dumps(out, ensure_ascii=False))
"""

PEER_IMGS_PY = r"""
import json, subprocess
p = subprocess.run(['docker', 'images', '--format', '{{.Repository}}:{{.Tag}}'], capture_output=True, text=True, timeout=15)
print(json.dumps(p.stdout.splitlines()[:25] if p.returncode == 0 else []))
"""


def get_peer_imgs(idx, hosts, user, password):
    try:
        time.sleep(0.15 * (idx % 4))
        with ssh_connect(idx, hosts, user, password, attempts=3) as client:
            cmd = shlex.join(["python3", "-c", PEER_IMGS_PY])
            stdin, out, err = client.exec_command(cmd, timeout=25)
            stdin.close()
            raw = out.read(8192).decode("utf-8", "replace").strip()
            return idx, json.loads(raw) if raw.startswith("[") else []
    except Exception:
        return idx, []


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
        cmd = shlex.join(["python3", "-c", PROBE_NODE0_PY])
        stdin, out, err = client.exec_command(cmd, timeout=90)
        stdin.close()
        raw = out.read(20000).decode("utf-8", "replace").strip()
        res = json.loads(raw) if raw.startswith("{") else {"raw": raw[:400]}

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(get_peer_imgs, i, hosts, user, password) for i in range(len(hosts))]
        sets = [set(f.result()[1]) for f in futs]
    res["common_8nodes"] = sorted(set.intersection(*sets)) if sets and all(sets) else []
    payload = re.sub(r"[<>|&$`]", " ", json.dumps(res, ensure_ascii=False))
    print(payload[:3800])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error_type": type(exc).__name__}))
        raise SystemExit(0)
