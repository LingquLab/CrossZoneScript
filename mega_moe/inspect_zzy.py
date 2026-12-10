#!/usr/bin/env python3
"""Read-only check of /workspace/zzy and /deepep-test inside deepep_test_ep64_94."""
import argparse
import json
from pathlib import Path
from ssh_util import PodSSH

REMOTE = r"""
import json, subprocess

inner = r'''
import json, pathlib, subprocess
rep = {}
for d in ('/workspace/zzy/main', '/workspace/zzy/smallbs_ab'):
    p = pathlib.Path(d)
    info = {'exists': p.is_dir()}
    if p.is_dir():
        info['ls'] = sorted(x.name for x in p.iterdir())[:25]
        if (p / '.git').exists():
            info['head'] = subprocess.run(['git', '-C', d, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
            info['status'] = subprocess.run(['git', '-C', d, 'status', '-sb'], capture_output=True, text=True).stdout.strip()[:200]
            info['remotes'] = subprocess.run(['git', '-C', d, 'remote', '-v'], capture_output=True, text=True).stdout.strip()[:400]
            info['submodules'] = {
                sub: (p / sub / 'include').is_dir() or (p / sub / '.git').exists()
                for sub in ('third-party/deep-jit', 'third-party/magic_enum')
            }
            helper = p / 'scripts/megamoe_git.sh'
            info['megamoe_git_sh'] = helper.read_text(errors='replace')[:1000] if helper.is_file() else None
    rep[d] = info
res_dir = pathlib.Path('/deepep-test/megamoe-ep64-results')
rep['results_ls'] = sorted(x.name for x in res_dir.iterdir())[-20:] if res_dir.is_dir() else None
# Also check cached code snapshots
for c in ('/workspace/zzy/main/.megamoe-runs/code', '/deepep-test/jit'):
    cp = pathlib.Path(c)
    rep[f'count:{c}'] = len(list(cp.iterdir())) if cp.is_dir() else None
# Check /opt/deepgemm-ep64/etc/hosts
rep['ep64_hosts'] = pathlib.Path('/opt/deepgemm-ep64/etc/hosts').read_text().split()
print(json.dumps(rep))
'''
r = subprocess.run(['docker', 'exec', 'deepep_test_ep64_94', '/usr/bin/python3', '-c', inner],
                   capture_output=True, text=True, timeout=60)
print(json.dumps({'rc': r.returncode, 'info': json.loads(r.stdout) if r.returncode == 0 else None, 'err': r.stderr[:500]}))
"""

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))
    ssh = PodSSH(target_host=args.get("controller", "141.61.94.99"))
    r = ssh.run_python(0, REMOTE, timeout=90)
    print(r["stdout"] if r.get("ok") else json.dumps({"ok": False, "err": r.get("stderr", "")[:500]}))
    return 0 if r.get("ok") else 1

if __name__ == "__main__":
    raise SystemExit(main())
