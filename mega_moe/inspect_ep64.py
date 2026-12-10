#!/usr/bin/env python3
"""Read-only inspection of deepep_test_ep64_94 across 94pod nodes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from ssh_util import PodSSH


REMOTE_NODE_DOCKER = r"""
import json, subprocess
ps = subprocess.run(['docker', 'ps', '--format', '{{.Names}}\t{{.Status}}'],
                    capture_output=True, text=True, timeout=15)
names = [line.split('\t')[0] for line in ps.stdout.splitlines() if line.strip()]
print(json.dumps({'containers': names, 'has_ep64_94': 'deepep_test_ep64_94' in names}))
"""


REMOTE_INSPECT_NODE0 = r"""
import json, subprocess

container = 'deepep_test_ep64_94'
insp = subprocess.run(['docker', 'inspect', container], capture_output=True, text=True, timeout=15)
out = {'container': container, 'inspect_rc': insp.returncode}
if insp.returncode == 0:
    info = json.loads(insp.stdout)[0]
    out['running'] = info['State']['Running']
    out['mounts'] = [
        {'src': m['Source'], 'dst': m['Destination'], 'rw': m['RW']}
        for m in info.get('Mounts', [])
    ][:15]
    inner = r'''
import hashlib, json, os, pathlib, shutil, subprocess
rep = {}
for p in ('/opt/deepgemm-ep64', '/workspace', '/deepep-test', '/workspace/zzy'):
    pp = pathlib.Path(p)
    rep[f'ls:{p}'] = sorted(x.name for x in pp.iterdir())[:30] if pp.is_dir() else None
bin_dir = pathlib.Path('/opt/deepgemm-ep64/bin')
rep['ep64_bin'] = sorted(x.name for x in bin_dir.iterdir()) if bin_dir.is_dir() else None
etc_dir = pathlib.Path('/opt/deepgemm-ep64/etc')
rep['ep64_etc'] = sorted(x.name for x in etc_dir.iterdir()) if etc_dir.is_dir() else None
pyw = bin_dir / 'python3'
if pyw.is_file():
    raw = pyw.read_bytes()
    rep['wrapper_sha256'] = hashlib.sha256(raw).hexdigest()
    rep['wrapper_text'] = raw.decode('utf-8', errors='replace')[:3500]
env_sh = etc_dir / 'worker-env.sh'
if env_sh.is_file():
    rep['worker_env'] = env_sh.read_text(errors='replace')[:1500]
rep['python312'] = pathlib.Path('/usr/local/python3.12.13/bin/python3.12').is_file()
rep['which_python3'] = shutil.which('python3')
rep['which_git'] = shutil.which('git')
rep['which_msprof'] = shutil.which('msprof')
rep['workspace_free_gib'] = round(shutil.disk_usage('/workspace').free / (1 << 30), 2) if pathlib.Path('/workspace').exists() else None
rep['deepep_free_gib'] = round(shutil.disk_usage('/deepep-test').free / (1 << 30), 2) if pathlib.Path('/deepep-test').exists() else None
# Locate any DeepGEMM-Ascend-public checkout inside /workspace
found = []
for root_name in ('/workspace', '/workspace/zzy', '/deepep-test'):
    rp = pathlib.Path(root_name)
    if rp.is_dir():
        for child in rp.iterdir():
            if child.is_dir() and 'deepgemm' in child.name.lower():
                found.append(str(child))
rep['deepgemm_dirs'] = found
# Check megamoe_git.sh and git ls-remote
helper = pathlib.Path('/workspace/zzy/DeepGEMM-Ascend-public/scripts/megamoe_git.sh')
if not helper.is_file():
    for d in found:
        cand = pathlib.Path(d) / 'scripts/megamoe_git.sh'
        if cand.is_file():
            helper = cand
            break
rep['git_helper'] = str(helper) if helper.is_file() else None
git_cmd = ['bash', str(helper)] if helper.is_file() else ['git']
for name, url, ref in [
    ('origin_main', 'https://github.com/baimangmang3/DeepGEMM-Ascend-public.git', 'develop/main'),
    ('fork_feat', 'https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git', 'feat/small-bs-mte-combine'),
]:
    try:
        r = subprocess.run(git_cmd + ['ls-remote', url, ref], capture_output=True, text=True, timeout=25,
                           env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
        rep[f'ls_remote_{name}'] = {'rc': r.returncode, 'out': r.stdout.strip()[:200], 'err': r.stderr.strip()[:200]}
    except Exception as exc:
        rep[f'ls_remote_{name}'] = {'error': type(exc).__name__}
print(json.dumps(rep))
'''
    r = subprocess.run(['docker', 'exec', container, '/usr/bin/python3', '-c', inner],
                       capture_output=True, text=True, timeout=90)
    out['exec_rc'] = r.returncode
    if r.returncode == 0:
        out['info'] = json.loads(r.stdout)
    else:
        out['exec_err'] = r.stderr[:1000]
print(json.dumps(out))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))
    ssh = PodSSH(target_host=args.get("controller", "141.61.94.99"))

    def check_node(idx):
        r = ssh.run_python(idx, REMOTE_NODE_DOCKER, timeout=30)
        if not r.get("ok"):
            return {"node": idx, "host": ssh.hosts[idx], "ok": False}
        d = json.loads(r["stdout"])
        return {"node": idx, "host": ssh.hosts[idx], "ok": True, "has_ep64_94": d["has_ep64_94"], "containers": d["containers"]}

    with ThreadPoolExecutor(max_workers=8) as pool:
        nodes = list(pool.map(check_node, range(len(ssh.hosts))))

    r0 = ssh.run_python(0, REMOTE_INSPECT_NODE0, timeout=120)
    node0 = json.loads(r0["stdout"]) if r0.get("ok") else {"ok": False, "err": r0.get("stderr", "")[:500]}

    print(json.dumps({"status": "OK", "npu_work_started": False, "nodes": nodes, "node0": node0}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
