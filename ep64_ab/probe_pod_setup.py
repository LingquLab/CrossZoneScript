#!/usr/bin/env python3
"""Read-only probe of filesystems, host CANN bisheng/python, and common docker images across Pod nodes."""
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
import glob, json, os, pathlib, subprocess

def run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or '').strip()
    except Exception as e:
        return -1, type(e).__name__

out = {}
_, df = run(['df', '-h'])
out['mounts'] = [ln[:100] for ln in df.splitlines()[:15]]
out['root_ls'] = sorted(os.listdir('/'))[:40]
out['home_ls'] = sorted(os.listdir('/home'))[:20] if os.path.isdir('/home') else []
out['mnt_ls'] = sorted(os.listdir('/mnt'))[:20] if os.path.isdir('/mnt') else []
out['bisheng_paths'] = sorted(glob.glob('/usr/local/Ascend/**/bisheng', recursive=True))[:6]
out['set_env_paths'] = sorted(glob.glob('/usr/local/Ascend/*/set_env.sh') + glob.glob('/usr/local/Ascend/*/*/set_env.sh'))[:8]
out['deepgemm_hits'] = sorted(
    glob.glob('/root/*DeepGEMM*') + glob.glob('/home/*/*DeepGEMM*') +
    glob.glob('/mnt/*DeepGEMM*') + glob.glob('/data/*DeepGEMM*') +
    glob.glob('/opt/*deepgemm*')
)[:10]

# Check python / torch_npu / bisheng inside the top candidate docker images using --rm? No, read-only docker inspect!
_, imgs = run(['docker', 'images', '--format', '{{.Repository}}:{{.Tag}}|{{.ID}}'])
out['images'] = [ln for ln in imgs.splitlines()[:12]]

# Check existing exited containers' Cmd/Binds/Env to see standard docker run setup on this Pod
_, cnames = run(['docker', 'ps', '-a', '--format', '{{.Names}}'])
c_info = {}
for c in cnames.splitlines()[:4]:
    rc, s = run(['docker', 'inspect', c])
    if rc == 0:
        item = json.loads(s)[0]
        hc = item.get('HostConfig', {})
        c_info[c] = {
            'image': item.get('Config', {}).get('Image', '')[:90],
            'net': hc.get('NetworkMode'),
            'ipc': hc.get('IpcMode'),
            'priv': hc.get('Privileged'),
            'binds': (hc.get('Binds') or [])[:10],
            'devices': [d.get('PathOnHost') for d in (hc.get('Devices') or [])][:6],
        }
out['sample_containers'] = c_info
print(json.dumps(out, ensure_ascii=False))
"""

PROBE_PEER_IMAGES_PY = r"""
import json, subprocess
p = subprocess.run(['docker', 'images', '--format', '{{.Repository}}:{{.Tag}}'], capture_output=True, text=True, timeout=15)
print(json.dumps(p.stdout.splitlines()[:20] if p.returncode == 0 else []))
"""


def peer_images(idx, hosts, user, password):
    try:
        time.sleep(0.15 * (idx % 4))
        with ssh_connect(idx, hosts, user, password, attempts=3) as client:
            cmd = shlex.join(["python3", "-c", PROBE_PEER_IMAGES_PY])
            stdin, out, err = client.exec_command(cmd, timeout=25)
            stdin.close()
            raw = out.read(4096).decode("utf-8", "replace").strip()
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
        stdin, out, err = client.exec_command(cmd, timeout=45)
        stdin.close()
        raw = out.read(16000).decode("utf-8", "replace").strip()
        res = json.loads(raw) if raw.startswith("{") else {"raw": raw[:500]}

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(peer_images, i, hosts, user, password) for i in range(len(hosts))]
        all_imgs = [set(f.result()[1]) for f in futs]
    common = sorted(set.intersection(*all_imgs)) if all_imgs and all(all_imgs) else []
    res["common_images_all_8_nodes"] = common[:15]
    payload = re.sub(r"[<>|&$`]", " ", json.dumps(res, ensure_ascii=False))
    print(payload[:3800])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error_type": type(exc).__name__}))
        raise SystemExit(0)
