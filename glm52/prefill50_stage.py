"""Stage the reference workload on the current green pair without launching it."""
import ast
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shlex
import subprocess

from source_check import BASE, CONTROLLER_SHA

REMOTE = '''import hashlib,json,subprocess,sys
from pathlib import Path
bundle=json.load(sys.stdin)
root=Path.home()/'.cache/glm52-prefill-f0e03742/prefill50-20261202-1'
root.mkdir(exist_ok=False)
for name,entry in bundle['files'].items():
    assert Path(name).name==name
    body=entry['body'];assert hashlib.sha256(body.encode()).hexdigest()==entry['sha256']
    target=root/name;target.write_text(body)
    if name.endswith('.py'):compile(body,name,'exec')
    if name.endswith('.sh'):subprocess.run(['bash','-n',str(target)],check=True)
node=next(n for n in bundle['nodes'] if n['port']==int(sys.argv[1]))
config={'NODE_RANK':str(node['rank']),'MASTER_ADDR':bundle['nodes'][0]['ip'],
        'HOST_IP':node['ip'],'DATA_IFACE':bundle['data_interface'],
        'MASTER_PORT':str(bundle['master_port']),'API_PORT':str(bundle['api_port'])}
(root/'node-config.json').write_text(json.dumps(config))
(root/'bundle.json').write_text(json.dumps(bundle))
print(json.dumps({'status':'STAGED','kernel_launch':False,'rank':node['rank'],
    'files':{n:e['sha256'] for n,e in bundle['files'].items()},'root':str(root)}))
'''


def main():
    source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(source).hexdigest() == CONTROLLER_SHA
    settings = {t.id: ast.literal_eval(n.value) for n in ast.parse(source).body
                if isinstance(n, ast.Assign) for t in n.targets
                if isinstance(t, ast.Name) and t.id in ('HOST', 'KEY')}
    bundle = Path(__file__).with_name('prefill50_bundle.json').read_bytes()

    def stage(port):
        cmd = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
               '-o', 'ConnectTimeout=15', '-i', settings['KEY'], '-p', str(port),
               settings['HOST'], shlex.join(['python3', '-c', REMOTE, str(port)])]
        p = subprocess.run(cmd, input=bundle, capture_output=True, timeout=120)
        (BASE / f'prefill50-stage-{port}.stderr').write_bytes(p.stderr)
        return dict(port=port, exit=p.returncode,
                    result=json.loads(p.stdout) if p.returncode==0 else None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(stage, (31414, 30138)))
    print(json.dumps(dict(hosts=hosts, status='PASS' if all(h['exit']==0 for h in hosts) else 'FAIL')))


if __name__ == '__main__':
    main()
