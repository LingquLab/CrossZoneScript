#!/usr/bin/env python3
"""在控制机检查容器部署元信息；原始诊断留在控制机。"""
import json
from pathlib import Path
import subprocess
import sys


def main():
    container = sys.argv[1]
    assert container == 'deepep_test'
    p = subprocess.run(['docker', 'inspect', container], capture_output=True, timeout=15)
    assert p.returncode == 0
    item = json.loads(p.stdout)[0]
    assert item['State']['Running']
    source = r'''
import ast, hashlib, json, os, pathlib, shutil, subprocess
p = pathlib.Path('/opt/deepgemm-ep64/bin/python3')
report = {'deployment_wrapper': p.is_file(), 'worker_env': pathlib.Path('/opt/deepgemm-ep64/etc/worker-env.sh').is_file(),
          'python312': pathlib.Path('/usr/local/python3.12.13/bin/python3.12').is_file(),
          'git': shutil.which('git') is not None, 'msprof': shutil.which('msprof') is not None}
if p.is_file():
 s = p.read_text(); tree = ast.parse(s)
 report['wrapper_sha256'] = hashlib.sha256(s.encode()).hexdigest()
 report['functions'] = [{'name': n.name, 'args': [a.arg for a in n.args.args],
  'calls': sorted(set(ast.unparse(x.func) for x in ast.walk(n) if isinstance(x, ast.Call)))[:50]}
  for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
 report['has_run_lock'] = 'flock' in s or 'LOCK_EX' in s
 report['has_npu_preflight'] = 'npu-smi' in s
 report['has_timeout'] = 'timeout' in s
 report['supports_configured'] = any(x['name'] == 'configured' for x in report['functions'])
report['npu_work_started'] = False
print(json.dumps(report))
'''
    p = subprocess.run(['docker', 'exec', container, '/usr/bin/python3', '-c', source],
                       capture_output=True, timeout=40)
    root = Path('/tmp/mega-moe-ceab9981-combine-ab')
    root.mkdir(exist_ok=True)
    (root / 'container-preflight.stdout.json').write_bytes(p.stdout)
    (root / 'container-preflight.stderr.log').write_bytes(p.stderr)
    assert p.returncode == 0 and not p.stderr
    report = json.loads(p.stdout)
    report['running'] = item['State']['Running']
    report['result_mount'] = next(({'source': m['Source'], 'destination': m['Destination'],
                                  'rw': m['RW']} for m in item['Mounts']
                                 if m['Destination'] == '/deepep-test'), None)
    print(json.dumps(report))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'status': 'FAIL', 'error_type': type(exc).__name__,
                          'npu_work_started': False}))
        raise SystemExit(2)
