#!/usr/bin/env python3
"""Read-only preflight on 94pod: check 8-node SSH, 64-card NPU occupancy, and deepep_test container."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from ssh_util import PodSSH


REMOTE_OCCUPANCY = r"""
import json, re, subprocess
from concurrent.futures import ThreadPoolExecutor

def check(dev):
    try:
        p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return {'dev': dev, 'state': 'unknown', 'procs': 0}
    if p.returncode != 0:
        return {'dev': dev, 'state': 'unknown', 'procs': 0}
    pids = re.findall(r'Process id\s*:\s*(\d+)', p.stdout, re.I)
    empty = 'No process in device.' in p.stdout
    if pids:
        return {'dev': dev, 'state': 'busy', 'procs': len(pids)}
    if empty:
        return {'dev': dev, 'state': 'idle', 'procs': 0}
    return {'dev': dev, 'state': 'unknown', 'procs': 0}

with ThreadPoolExecutor(max_workers=8) as pool:
    devs = list(pool.map(check, range(8)))
print(json.dumps({'devices': devs}))
"""


REMOTE_CONTAINER_CHECK = r"""
import hashlib, json, pathlib, shutil, subprocess

out = {'npu_work_started': False}
ps = subprocess.run(['docker', 'ps', '--format', '{{.Names}}\t{{.Status}}\t{{.Image}}'],
                    capture_output=True, text=True, timeout=15)
out['docker_ps_rc'] = ps.returncode
out['containers'] = [line.split('\t') for line in ps.stdout.splitlines() if line.strip()]

container = 'deepep_test'
insp = subprocess.run(['docker', 'inspect', container], capture_output=True, text=True, timeout=15)
out['deepep_test_exists'] = insp.returncode == 0
if insp.returncode == 0:
    info = json.loads(insp.stdout)[0]
    out['deepep_test_running'] = info['State']['Running']
    out['mounts'] = [
        {'src': m['Source'], 'dst': m['Destination'], 'rw': m['RW']}
        for m in info.get('Mounts', [])
        if m['Destination'] in ('/deepep-test', '/workspace', '/opt/deepgemm-ep64')
    ]
    inner = r'''
import hashlib, json, os, pathlib, shutil, subprocess
rep = {}
p = pathlib.Path('/opt/deepgemm-ep64/bin/python3')
rep['wrapper_exists'] = p.is_file()
if p.is_file():
    raw = p.read_bytes()
    rep['wrapper_sha256'] = hashlib.sha256(raw).hexdigest()
    rep['wrapper_head'] = raw.decode('utf-8', errors='replace')[:2500]
env_sh = pathlib.Path('/opt/deepgemm-ep64/etc/worker-env.sh')
rep['worker_env_exists'] = env_sh.is_file()
if env_sh.is_file():
    rep['worker_env_text'] = env_sh.read_text(errors='replace')[:1500]
rep['bin_files'] = sorted(x.name for x in pathlib.Path('/opt/deepgemm-ep64/bin').iterdir()) if pathlib.Path('/opt/deepgemm-ep64/bin').is_dir() else []
rep['python312'] = pathlib.Path('/usr/local/python3.12.13/bin/python3.12').is_file()
rep['cache_dir_exists'] = pathlib.Path('/workspace/zzy/DeepGEMM-Ascend-public/.megamoe-runs/code').is_dir()
rep['git_helper_exists'] = pathlib.Path('/workspace/zzy/DeepGEMM-Ascend-public/scripts/megamoe_git.sh').is_file()
rep['workspace_free_gib'] = round(shutil.disk_usage('/workspace').free / (1 << 30), 2) if pathlib.Path('/workspace').exists() else None
rep['results_free_gib'] = round(shutil.disk_usage('/deepep-test').free / (1 << 30), 2) if pathlib.Path('/deepep-test').exists() else None
# Check git ls-remote reachability (read-only)
helper = pathlib.Path('/workspace/zzy/DeepGEMM-Ascend-public/scripts/megamoe_git.sh')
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
    out['container_exec_rc'] = r.returncode
    if r.returncode == 0:
        out['container_info'] = json.loads(r.stdout)
    else:
        out['container_exec_err'] = r.stderr[:1000]
print(json.dumps(out))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))

    ssh = PodSSH(
        target_host=args.get("controller", "141.61.94.99"),
        cred_file=args.get("cred_file"),
    )

    def probe_node(idx):
        res = ssh.run_python(idx, REMOTE_OCCUPANCY, timeout=45)
        if not res.get("ok"):
            return {"node": idx, "host": ssh.hosts[idx], "auth": res.get("auth"), "ok": False, "error": res.get("error") or res.get("stderr", "")[:200]}
        data = json.loads(res["stdout"])
        states = [d["state"] for d in data["devices"]]
        return {"node": idx, "host": ssh.hosts[idx], "auth": res.get("auth"), "ok": True, "cards": states}

    with ThreadPoolExecutor(max_workers=8) as pool:
        nodes = list(pool.map(probe_node, range(len(ssh.hosts))))

    counts = Counter()
    for n in nodes:
        if n["ok"]:
            counts.update(n["cards"])
        else:
            counts["unknown"] += 8

    c_res = ssh.run_python(0, REMOTE_CONTAINER_CHECK, timeout=120)
    container_report = json.loads(c_res["stdout"]) if c_res.get("ok") else {"ok": False, "error": c_res.get("error") or c_res.get("stderr", "")[:500]}

    report = {
        "status": "OK",
        "npu_work_started": False,
        "hosts": ssh.hosts,
        "occupancy_counts": {k: counts[k] for k in ("idle", "busy", "unknown")},
        "nodes": nodes,
        "controller_container": container_report,
    }
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
