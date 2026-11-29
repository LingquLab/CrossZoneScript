"""Read only the pinned API build's saved evidence; never rebuild or launch."""
import ast
import concurrent.futures
import json
import pathlib
import subprocess

source = pathlib.Path(__file__).with_name('ep32_build_rdma_api.py').read_text()
revision = next(ast.literal_eval(n.value) for n in ast.parse(source).body
                if isinstance(n, ast.Assign) and any(isinstance(v, ast.Name) and v.id == 'REVISION'
                                                    for v in n.targets))
remote = '''
import json,pathlib,re
root=pathlib.Path('/root/deepep-rdma-REVISION')
logs=[]
for name in ('setup.log','configure.log','build.log'):
 p=root/name
 if p.exists():
  lines=p.read_text(errors='replace').splitlines()
  selected=[line[:700] for line in lines if re.search(r'error:|fatal error|undefined reference|CMake Error|not found|No such file|FAILED|note: candidate|note:.*requires|note:.*instantiation',line,re.I)]
  logs.append({'file':name,'diagnostics':selected[:35],'tail':[line[:400] for line in lines[-5:]]})
print(json.dumps({'root_exists':root.exists(),'logs':logs,'probe_exists':(root/'build/experiments/ubx_dispatch/deepep_rdma_hardware').exists()}))
'''.replace('REVISION', revision[:12])


def run(host):
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                        'root@' + host, 'python3 -'], input=remote.encode(), capture_output=True, timeout=40)
    assert p.returncode == 0, 'Diagnostic SSH failed on ' + host
    return {'host': host, 'evidence': json.loads(p.stdout)}


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    hosts = list(pool.map(run, ['90.90.93.86', '90.90.93.83']))
saved = pathlib.Path('ep32-build-summary-' + revision[:12] + '.json')
print(json.dumps({'purpose': 'read saved build evidence only; no rebuild or NPU launch',
                  'revision': revision, 'hosts': hosts,
                  'saved_summary': json.loads(saved.read_text()) if saved.exists() else None}))
