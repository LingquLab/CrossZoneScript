"""Deploy pinned fixtures and run only the authorized EP64 pool after all devices are idle."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import time


ROOT = '/tmp/pr3-recvbench-20261217-pr1-r3'
HOSTS = ['ep64-' + str(n) for n in range(57, 65)]
PORTS = [(59480, 59544), (60480, 60544), (61480, 61544), (62480, 62544)]
RUNC = 'runc --root /run/pr3-portable-state exec deepep-tilexr-pr3 /opt/pr3/venv/bin/python3 -c '
COMPATIBILITY = dict(base_revision='d7a9c0e0bb9272b58fe77649b59d9cbf31d5d64f',
    tilexr_revision='365cb557d05ffa9d94e5d04b41596d08a3df0385', modified_file='csrc/apis/aclnn.hpp',
    original_sha256='e5e16c1276ed0efe91292d4999d539fe6fd7d03b4b88851cbb3445fe21fe74d9',
    compatible_sha256='b1e24c2c31e67887dba4adc274bd8298ce25384c3ee35bfbb973058f8b161825',
    scope='Host-only optional SYRK guard; unavailable SYRK explicitly rejected')


def records(data):
    result = []
    for line in data.decode(errors='replace').splitlines():
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            result.append(value)
    return result


def fail(phase, rows):
    compact = []
    for row in rows:
        result = row.get('result') or {}
        if row.get('ssh_exit') == 0 and result.get('status') == 'PASS':
            continue
        compact.append(dict(alias=row.get('alias'), exit=row.get('ssh_exit'),
            error=row.get('error'), status=result.get('status'),
            error_tail=[line[:750] for line in (result.get('diagnostic_messages') or row.get('error_tail') or result.get('error_tail', []))[:3]]))
    raise RuntimeError(json.dumps(dict(phase=phase, failure_count=len(compact), failures=compact[:2]), ensure_ascii=True))


class Control:
    def __init__(self):
        native = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'System32/OpenSSH/ssh.exe'
        self.ssh = str(native) if native.is_file() else shutil.which('ssh')
        assert self.ssh, 'SSH unavailable'
        self.directory = Path.cwd() / 'rbp-r3p-control'
        self.directory.mkdir(exist_ok=True)
        here = Path(__file__).resolve().parent
        self.worker = (here / 'worker.py').read_bytes()
        self.node = (here / 'node.py').read_bytes()
        compile(self.worker, 'recvbench-pr1p-worker.py', 'exec')
        compile(self.node, 'recvbench-pr1p-node.py', 'exec')
        self.worker_sha = hashlib.sha256(self.worker).hexdigest()

    def call(self, alias, command, *, payload=None, label, timeout=90):
        options = ['-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                   '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3']
        row = dict(alias=alias)
        try:
            process = subprocess.run([self.ssh, *options, alias, command], input=payload,
                                     capture_output=True, timeout=timeout)
            (self.directory / (label + '-' + alias + '.stdout')).write_bytes(process.stdout)
            (self.directory / (label + '-' + alias + '.stderr')).write_bytes(process.stderr)
            parsed = records(process.stdout)
            row.update(ssh_exit=process.returncode, result=parsed[-1] if parsed else None)
            if process.returncode:
                row['error_tail'] = [s[:500] for s in process.stderr.decode(errors='replace').splitlines()
                    if s.strip() and not s.startswith('Authorized users only.')][-4:]
        except subprocess.TimeoutExpired:
            row.update(ssh_exit=124, result=None, error='SSH timeout; inspect remote effects before recovery')
        return row

    def deploy(self):
        files = {'recvbench-pr1p-worker.py': self.worker.decode(), 'recvbench-pr1p-node.py': self.node.decode(),
            'host-compatibility.json': json.dumps(COMPATIBILITY, indent=2)}
        guest = r'''
import hashlib,json,sys
from pathlib import Path
r=Path(ROOT_PATH);bundle=json.loads(sys.stdin.buffer.read())
ready=json.loads((r/'build/runtime-distributed.json').read_text());assert ready['status']=='PASS'
for name,text in bundle.items():
 p=r/name;raw=text.encode()
 if p.exists():assert p.read_bytes()==raw,('Existing script differs',name)
 else:p.write_bytes(raw)
compile((r/'recvbench-pr1p-worker.py').read_bytes(),'worker','exec')
compile((r/'recvbench-pr1p-node.py').read_bytes(),'node','exec')
for rel in ('tmp','jit/baseline','jit/candidate','torch-extensions'):
 (r/rel).mkdir(parents=True,exist_ok=True)
assert not (r/'run-baseline-balanced-02').exists() and not (r/'run-candidate-balanced-02').exists()
print(json.dumps({'status':'PASS','worker_sha256':hashlib.sha256((r/'recvbench-pr1p-worker.py').read_bytes()).hexdigest(),'npu_workload_started':False}))
'''.replace('ROOT_PATH', repr(ROOT))
        payload = json.dumps(files).encode()
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(pool.map(lambda host: self.call(host, RUNC + shlex.quote(guest),
                payload=payload, label='deploy', timeout=120), HOSTS))
        report = dict(status='PASS' if all(row.get('ssh_exit') == 0 and row.get('result', {}) and
            row['result'].get('status') == 'PASS' and row['result']['worker_sha256'] == self.worker_sha
            for row in rows) else 'FAIL', hosts=rows, worker_sha256=self.worker_sha,
            npu_workload_started=False)
        (self.directory / 'deploy-result.json').write_text(json.dumps(report, indent=2))
        if report['status'] != 'PASS':
            fail('script-deployment', rows)
        print(json.dumps(report), flush=True)

    def prerequisites(self, variant):
        code = r'''
import hashlib,json,os,socket
from pathlib import Path
r=Path(ROOT_PATH);variant=VARIANT;active=[]
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:args=(p/'cmdline').read_bytes().split(b'\0')
 except OSError:continue
 if any(a.decode(errors='replace') in (str(r/'recvbench-pr1p-worker.py'),str(r/'recvbench-pr1p-node.py')) for a in args):active.append(int(p.name))
ports=[]
for pair in PORT_PAIRS:
 sockets=[];available=True
 try:
  for port in pair:
   s=socket.socket();sockets.append(s);s.bind(('0.0.0.0',port))
 except OSError:available=False
 finally:
  for s in sockets:s.close()
 ports.append({'pair':pair,'available':available})
assert not active,('Existing task worker',active)
assert not (r/('run-'+variant+'-balanced-02')).exists(),'Run already exists; do not replay'
d=json.loads((r/'build/runtime-distributed.json').read_text());assert d['status']=='PASS'
p=json.loads((r/'build/readiness-probe/run-result.json').read_text());assert p['status']=='PASS' and p['fixed_epoch_rows']==[7,7]
worker=hashlib.sha256((r/'recvbench-pr1p-worker.py').read_bytes()).hexdigest()
print(json.dumps({'status':'PASS','ports':ports,'worker_sha256':worker,'npu_workload_started':False}))
'''.replace('ROOT_PATH', repr(ROOT)).replace('VARIANT', repr(variant)).replace('PORT_PAIRS', repr(PORTS))
        with ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(lambda host: self.call(host, RUNC + shlex.quote(code),
                label=variant + '-precheck'), HOSTS))
        if not all(row.get('ssh_exit') == 0 and row.get('result') and
                   row['result']['worker_sha256'] == self.worker_sha for row in rows):
            fail('launch-prerequisites', rows)
        common = [pair for index, pair in enumerate(PORTS)
                  if all(row['result']['ports'][index]['available'] for row in rows)]
        if not common:
            raise RuntimeError('No common free control ports; port probes do not reserve resources')
        (self.directory / (variant + '-ports.json')).write_text(json.dumps(common[0]))
        return common[0]

    def occupancy(self, label, health):
        code = r'''
from concurrent.futures import ThreadPoolExecutor
import json,re,subprocess
def one(d):
 try:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(d)],capture_output=True,text=True,timeout=12)
  state='unknown'
  if p.returncode==0:
   if re.search(r'Process id\s*:',p.stdout):state='busy'
   elif re.search(r'NPU ID\s*:\s*'+str(d)+r'(?:\s|$)',p.stdout):state='idle'
  return {'device':d,'state':state,'exit':p.returncode}
 except subprocess.TimeoutExpired:return {'device':d,'state':'unknown','exit':124}
with ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(one,range(8)))
warnings=[]
if GET_HEALTH:
 def get_health(d):
  try:
   p=subprocess.run(['npu-smi','info','-t','health','-i',str(d)],capture_output=True,text=True,timeout=8)
   return {'device':d,'exit':p.returncode,'lines':[s.strip() for s in p.stdout.splitlines() if any(k in s for k in ('Health Status','Error Code','Error Information'))][:3]}
  except subprocess.TimeoutExpired:return {'device':d,'exit':124}
 with ThreadPoolExecutor(max_workers=8) as pool:warnings=list(pool.map(get_health,range(8)))
print(json.dumps({'devices':devices,'all_idle':all(d['state']=='idle' for d in devices),'health_record_only':warnings}))
'''.replace('GET_HEALTH', repr(health))
        with ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(lambda host: self.call(host, 'python3 -c ' + shlex.quote(code),
                label=label, timeout=40), HOSTS))
        return dict(utc=time.time(), hosts=rows, all_64_idle=all(row.get('ssh_exit') == 0 and
            row.get('result') and row['result'].get('all_idle') for row in rows))

    def reserve(self):
        code = (Path(__file__).parent / 'host_lease.py').read_text()
        leases = []
        def one(host):
            argv = [self.ssh, '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3', host,
                'python3 -c ' + shlex.quote(code)]
            process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            line = process.stdout.readline()
            record = json.loads(line) if line else dict(kind='error', detail='No host lock receipt')
            return dict(host=host, process=process, record=record)
        with ThreadPoolExecutor(max_workers=8) as pool:
            leases = list(pool.map(one, HOSTS))
        return leases

    def release(self, leases, label):
        reports = []
        for item in leases:
            p = item['process']
            if p.poll() is None:
                try:
                    p.stdin.write(b'{"action":"release"}\n');p.stdin.flush()
                except BrokenPipeError:pass
            if p.stdin:
                try:p.stdin.close()
                except BrokenPipeError:pass
                p.stdin=None
        for item in leases:
            p = item['process']
            out,err = p.communicate(timeout=45)
            (self.directory / (label+'-'+item['host']+'.stderr')).write_bytes(err)
            released = records(out)
            reports.append(dict(host=item['host'],ssh_exit=p.returncode,
                released=any(row.get('kind')=='released' for row in released),
                lock_was_held=item['record'].get('kind')=='locked'))
        (self.directory / (label+'-locks-released.json')).write_text(json.dumps(reports,indent=2))
        assert all(row['ssh_exit']==0 and (row['released'] or not row['lock_was_held']) for row in reports),reports
        return reports

    def run(self, variant, checks):
        assert variant=='candidate'
        assert json.loads((self.directory/'deploy-result.json').read_text())['status']=='PASS'
        started=self.directory/(variant+'-launch-started.json')
        assert not started.exists(),'A launch already exists: inspect saved receipts, never replay'
        history=self.directory/(variant+'-occupancy.json')
        observations=json.loads(history.read_text()) if history.exists() else []
        if observations:time.sleep(min(60.,max(0.,observations[-1]['utc']+60-time.time())))
        for index in range(checks):
            begin=time.monotonic()
            observation=self.occupancy(variant+'-occupancy-'+str(len(observations)),index==0)
            observation['all_eight_host_locks']=False
            leases=[]
            if observation['all_64_idle']:
                leases=self.reserve()
                observation['host_lock_receipts']=[dict(host=x['host'],**x['record']) for x in leases]
                observation['all_eight_host_locks']=all(x['record']['kind']=='locked' and x['process'].poll() is None for x in leases)
                if observation['all_eight_host_locks']:
                    # Close the race between the initial idle observation and obtaining every host lock.
                    held=self.occupancy(variant+'-idle-under-lock-'+str(len(observations)),False)
                    observation['idle_under_all_locks']=held
                    observation['all_64_idle']=held['all_64_idle']
            observations.append(observation);history.write_text(json.dumps(observations,indent=2))
            if observation['all_64_idle'] and observation['all_eight_host_locks']:
                try:
                    ports=self.prerequisites(variant)
                    proof=dict(variant=variant,utc=time.time(),ports=ports,worker_sha256=self.worker_sha,
                        all_64_idle_at_launch=True,host_lock_path='/tmp/megamoe-eight-npu.lock',
                        all_eight_host_locks_at_launch=True,host_locks=observation['host_lock_receipts'])
                    started.write_text(json.dumps(proof,indent=2))
                    for node,item in enumerate(leases):
                        argv=['runc','--root','/run/pr3-portable-state','exec','deepep-tilexr-pr3',
                            '/opt/pr3/venv/bin/python3',ROOT+'/recvbench-pr1p-node.py','--node',str(node),
                            '--variant',variant,'--master-port',str(ports[0]),'--tilexr-port',str(ports[1]),
                            '--worker-sha256',self.worker_sha]
                        item['process'].stdin.write((json.dumps(dict(action='run',command=argv))+'\n').encode())
                        item['process'].stdin.flush()
                    def finished(item):
                        raw=item['process'].stdout.readline()
                        row=json.loads(raw) if raw else dict(kind='error',exit=125,result=None)
                        (self.directory/(variant+'-run-'+item['host']+'.json')).write_text(json.dumps(row,indent=2))
                        return dict(alias=item['host'],ssh_exit=row.get('exit',125),result=row.get('result'),error_tail=row.get('error_tail',[]))
                    with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(finished,leases))
                    success=all(row['ssh_exit']==0 and row['result'] and row['result'].get('status')=='PASS' for row in rows)
                    result=dict(status='PASS' if success else 'FAIL',variant=variant,hosts=rows,
                        worker_sha256=self.worker_sha,all_64_idle_at_launch=True,all_eight_host_locks_at_launch=True,
                        host_lock_path='/tmp/megamoe-eight-npu.lock',host_locks=proof['host_locks'],
                        launched=True,npu_workload_started=True,occupancy_checks=len(observations))
                    (self.directory/(variant+'-result.json')).write_text(json.dumps(result,indent=2))
                finally:
                    released=self.release(leases,variant+'-final');leases=[]
                result['host_locks_released']=released
                (self.directory/(variant+'-result.json')).write_text(json.dumps(result,indent=2))
                if not success:fail(variant+'-run',rows)
                print(json.dumps(result),flush=True);return
            if leases:self.release(leases,variant+'-idle-'+str(len(observations)))
            if index+1<checks:time.sleep(max(0.,60-(time.monotonic()-begin)))
        print(json.dumps(dict(status='WAITING_FOR_IDLE_OR_LOCK',variant=variant,checks=checks,launched=False,
            npu_workload_started=False,latest=observations[-1])),flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert set(args) <= {'action', 'checks'}
    assert args['action'] in ('deploy', 'deploy-candidate', 'candidate')
    checks = args.get('checks', 10)
    assert isinstance(checks, int) and 1 <= checks <= 30
    control = Control()
    if args['action'] in ('deploy', 'deploy-candidate'):
        control.deploy()
        if args['action'] == 'deploy-candidate':
            control.run('candidate', checks)
    else:
        control.run(args['action'], checks)


if __name__ == '__main__':
    main()
