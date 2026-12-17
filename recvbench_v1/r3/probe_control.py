"""Run the focused UB-stage probe once on an idle card and preserve its receipt."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import time

ROOT = '/tmp/pr3-recvbench-20261217-ep64-r3'
COMMIT = 'a7bd0da602334cb98a2873b79493addd44039d98'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args == {'host': 'ep64-63', 'device': 7}
    native = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'System32/OpenSSH/ssh.exe'
    ssh = str(native) if native.is_file() else shutil.which('ssh')
    assert ssh
    saved = Path.cwd() / 'rb-r3-probe'
    saved.mkdir(exist_ok=True)

    def call(command, label, timeout=60):
        p = subprocess.run([ssh, '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', args['host'], command],
            capture_output=True, timeout=timeout)
        (saved / (label + '.stdout')).write_bytes(p.stdout)
        (saved / (label + '.stderr')).write_bytes(p.stderr)
        if p.returncode:
            raise RuntimeError(json.dumps(dict(phase=label, exit=p.returncode,
                error_tail=[s[:650] for s in p.stderr.decode(errors='replace').splitlines()
                    if s.strip() and not s.startswith('Authorized users only.')][-5:])))
        records = []
        for line in p.stdout.decode(errors='replace').splitlines():
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                records.append(value)
        assert records
        return records[-1]

    idle = r'''
import json,re,subprocess
p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','7'],capture_output=True,text=True,timeout=12)
state='unknown'
if p.returncode==0:
 if re.search(r'Process id\s*:',p.stdout):state='busy'
 elif re.search(r'NPU ID\s*:\s*7(?:\s|$)',p.stdout):state='idle'
try:
 h=subprocess.run(['npu-smi','info','-t','health','-i','7'],capture_output=True,text=True,timeout=10)
 health={'exit':h.returncode,'lines':[s.strip() for s in h.stdout.splitlines() if any(k in s for k in ('Health Status','Error Code','Error Information'))][:3]}
except subprocess.TimeoutExpired:health={'exit':124}
print(json.dumps({'device':7,'state':state,'health_record_only':health}))
'''
    observations = []
    for index in range(10):
        begin = time.monotonic()
        observation = call('python3 -c ' + shlex.quote(idle), 'idle-' + str(index), 35)
        observations.append(observation)
        (saved / 'occupancy.json').write_text(json.dumps(observations, indent=2), encoding='utf-8')
        if observation['state'] == 'idle':
            break
        if index == 9:
            print(json.dumps(dict(status='WAITING_FOR_IDLE', launched=False, latest=observation)))
            return
        time.sleep(max(0., 60 - (time.monotonic() - begin)))
    guest = r'''
import hashlib,json,subprocess,time
from pathlib import Path
r=Path(ROOT_PATH);b=r/'build/readiness-probe'
compiled=json.loads((r/'build/result.json').read_text());assert compiled['status']=='PASS' and compiled['commit']==COMMIT
assert compiled['readiness_probe_compiled']
for phase in ('device','link','host'):assert json.loads((b/(phase+'.json')).read_text())['exit']==0
result=b/'run-result.json'
if result.exists():
 report=json.loads(result.read_text());assert report['status']=='PASS';print(json.dumps(report))
else:
 assert not (b/'run-started.json').exists(),'Prior probe effects unknown; inspect retained receipts'
 (b/'run-started.json').write_text(json.dumps({'device':7,'utc':time.time()}))
 p=subprocess.run([str(b/'probe'),str(b/'kernel.o'),'7'],capture_output=True,timeout=60,cwd=b)
 (b/'run.stdout').write_bytes(p.stdout);(b/'run.stderr').write_bytes(p.stderr)
 (b/'run-execution.json').write_text(json.dumps({'exit':p.returncode}))
 if p.returncode:raise RuntimeError(json.dumps({'phase':'readiness-probe','exit':p.returncode,'stdout_tail':p.stdout.decode(errors='replace').splitlines()[-3:],'error_tail':p.stderr.decode(errors='replace').splitlines()[-3:]}))
 text=p.stdout.decode(errors='replace');start=text.rfind('{"status":')
 assert start>=0,'Probe JSON missing from saved output'
 report,end=json.JSONDecoder().raw_decode(text[start:]);assert not text[start+end:].strip()
 assert report['status']=='PASS'
 assert report['old_epoch_rows']==[7,0x12345678decafbad] and report['fixed_epoch_rows']==[7,7]
 assert report['metadata_records']==8
 report.update(source_commit=COMMIT,kernel_sha256=hashlib.sha256((b/'kernel.o').read_bytes()).hexdigest(),harness_sha256=hashlib.sha256((b/'probe').read_bytes()).hexdigest(),scope='Focused two-source readiness correctness; not a performance measurement',npu_workload_started=True)
 result.write_text(json.dumps(report,indent=2));print(json.dumps(report))
'''.replace('ROOT_PATH', repr(ROOT)).replace('COMMIT', repr(COMMIT))
    command = shlex.join(['runc', '--root', '/run/pr3-portable-state', 'exec', 'deepep-tilexr-pr3', 'bash', '-c',
        'source "$1"; shift; exec "$@"', 'readiness', '/opt/pr3/runtime.env.sh', '/opt/pr3/venv/bin/python3', '-c', guest])
    result = call(command, 'probe', 90)
    assert result['status'] == 'PASS'
    result.update(host=args['host'], device=7, idle_at_launch=True)
    destination = Path.home() / 'Desktop/URMA技术报告/megamoe/recv_block_bench_20261217_5acbd76/readiness-probe'
    destination.mkdir(parents=True, exist_ok=True)
    (destination / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    result['destination'] = str(destination)
    (saved / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=True))


if __name__ == '__main__':
    main()
