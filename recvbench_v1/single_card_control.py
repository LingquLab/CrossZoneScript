"""Build and reproduce the supplied single-card fixture, then preserve native traces in Green."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tarfile
import time

ROOT = '/tmp/pr3-recvbench-20261217-v1'
SOURCE = '/tmp/codex-pr3-fw1-d7a9c0e-ep64-bs256-t1-20261216/DeepGEMM-Ascend-recv-v5-candidate'
ENV = '/opt/pr3/runtime.env.sh'


def parse(data):
    result = []
    for line in data.decode(errors='replace').splitlines():
        try: value = json.loads(line)
        except ValueError: continue
        if isinstance(value, dict): result.append(value)
    return result


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    host, device, reps = args.get('host', 'ep64-59'), args.get('device', 7), args.get('repetitions', 500)
    assert host in ['ep64-' + str(n) for n in range(57, 65)] and device in range(8) and reps == 500
    native = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'System32/OpenSSH/ssh.exe'
    ssh = str(native) if native.is_file() else shutil.which('ssh'); assert ssh
    saved = Path.cwd() / 'recvbench-v1-single-card'; saved.mkdir(exist_ok=True)
    def call(command, label, payload=None, timeout=120):
        p = subprocess.run([ssh, '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
            '-o', 'ServerAliveInterval=5', host, command], input=payload, capture_output=True, timeout=timeout)
        (saved / (label + '.stdout')).write_bytes(p.stdout); (saved / (label + '.stderr')).write_bytes(p.stderr)
        if p.returncode:
            raise RuntimeError(json.dumps(dict(phase=label, ssh_exit=p.returncode,
                error_tail=[s[:500] for s in p.stderr.decode(errors='replace').splitlines()
                    if s.strip() and not s.startswith('Authorized users only.')][-4:])))
        return p.stdout
    def guest(code, label, payload=None, timeout=120):
        argv = ['runc', '--root', '/run/pr3-portable-state', 'exec', 'deepep-tilexr-pr3', 'bash', '-c',
            'source "$1"; shift; exec "$@"', 'recvbench', ENV, '/opt/pr3/venv/bin/python3', '-c', code]
        return call(shlex.join(argv), label, payload, timeout)
    resource = Path(__file__).parent
    bundle = {name: (resource / name).read_text(encoding='utf-8') for name in ('recv_bench_final.asc', 'recv_harness.cpp', 'analyze.py')}
    prepare = r'''
import hashlib,json,os,subprocess,sys
from pathlib import Path
r=Path(ROOT_PATH);source=Path(SOURCE_PATH);r.mkdir(exist_ok=True)
(r/'tmp').mkdir(exist_ok=True);os.environ['TMPDIR']=str(r/'tmp')
files=json.loads(sys.stdin.buffer.read())
for name,text in files.items():
 p=r/name;raw=text.encode()
 if p.exists():assert p.read_bytes()==raw,('Source identity changed',name)
 else:p.write_bytes(raw)
include=source/'deep_gemm/include';h=hashlib.sha256()
for p in sorted(include.rglob('*.hpp')):
 h.update(p.relative_to(include).as_posix().encode()+b'\0');h.update(p.read_bytes())
assert h.hexdigest()=='c40518fe5d9242b4ae821d7b0b4072f654a5bd1ec7fd422e71de4f00f3d1e4d0','Qualified base headers missing or different'
c=Path('/usr/local/Ascend/cann-9.2.1');asc=c/'aarch64-linux'
commands=[('device',[str(c/'bin/bisheng'),'-O2','--npu-arch=dav-3510','--cce-aicore-only','-mllvm','-enable-hiipu-vf-loop-unroll','-mllvm','-cce-aicore-dcpreload-args=false','--cce-disable-vf-stack-reserved-ubuf','-std=c++20','-std=c++17','-Wno-deprecated-declarations','-I'+str(include),'-I'+str(asc/'asc/include/adv_api'),str(r/'recv_bench_final.asc'),'-o',str(r/'kernel.rel.o')]),
 ('link',[str(c/'bin/ld.lld'),'-m','aicorelinux','-Ttext','0','--no-mmap-output-file',str(r/'kernel.rel.o'),'-o',str(r/'kernel.o')]),
 ('host',['/usr/bin/g++','-O2','-std=c++17','-I'+str(asc/'include'),str(r/'recv_harness.cpp'),'-L'+str(asc/'lib64'),'-Wl,-rpath,'+str(asc/'lib64'),'-lascendcl','-o',str(r/'rb')])]
for phase,command in commands:
 receipt=r/(phase+'.json')
 if receipt.exists():assert json.loads(receipt.read_text())['exit']==0;continue
 (r/(phase+'-started.json')).write_text(json.dumps({'phase':phase,'argv':command}))
 p=subprocess.run(command,capture_output=True,timeout=180,cwd=r)
 (r/(phase+'.stdout')).write_bytes(p.stdout);(r/(phase+'.stderr')).write_bytes(p.stderr)
 result={'phase':phase,'exit':p.returncode}
 receipt.write_text(json.dumps(result))
 if p.returncode:raise RuntimeError(json.dumps(dict(result,error_tail=p.stderr.decode(errors='replace').splitlines()[-4:])))
identity={'base_revision':'5acbd76447fd6e7380fe79923ab28ee60c6e89c0','header_sha256':h.hexdigest(),'cann_root':str(c),'arch':3510,'kernel_sha256':hashlib.sha256((r/'kernel.o').read_bytes()).hexdigest(),'harness_sha256':hashlib.sha256((r/'rb').read_bytes()).hexdigest(),'sources':{n:hashlib.sha256((r/n).read_bytes()).hexdigest() for n in files}}
(r/'identity.json').write_text(json.dumps(identity,indent=2))
print(json.dumps({'status':'PASS','phase':'cpu-prepare','identity':identity,'npu_workload_started':False}))
'''.replace('ROOT_PATH', repr(ROOT)).replace('SOURCE_PATH', repr(SOURCE))
    prepared = parse(guest(prepare, 'prepare', json.dumps(bundle).encode(), 580))[-1]
    assert prepared['status'] == 'PASS'
    probe = r'''
import json,re,subprocess
d=DEVICE
p=subprocess.run(['ps','-eo','pid=,comm='],capture_output=True,text=True,timeout=5)
guards=[s.split()[0] for s in p.stdout.splitlines() if len(s.split())==2 and s.split()[1]=='guard_00870334.']
state='unknown'
try:
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(d)],capture_output=True,text=True,timeout=12)
 if p.returncode==0:
  if re.search(r'Process id\s*:',p.stdout):state='busy'
  elif re.search(r'NPU ID\s*:\s*'+str(d)+r'(?:\s|$)',p.stdout):state='idle'
except subprocess.TimeoutExpired:pass
try:
 health=subprocess.run(['npu-smi','info','-t','health','-i',str(d)],capture_output=True,text=True,timeout=10)
 health_exit=health.returncode;lines=[s.strip() for s in health.stdout.splitlines() if any(k in s for k in ('Health Status','Error Code','Error Information'))][:3]
except subprocess.TimeoutExpired:health_exit=124;lines=[]
print(json.dumps({'device':d,'state':state,'known_external_guard_pids':guards,'health_exit':health_exit,'health_record_only':lines}))
'''.replace('DEVICE', str(device))
    summaries, checks = [], []
    for mode, variant in enumerate(('baseline', 'optimized')):
        for attempt in range(10):
            before = time.monotonic()
            status = parse(call('python3 -c ' + shlex.quote(probe), variant + '-idle-' + str(attempt), timeout=35))[-1]
            checks.append(status)
            if status['state'] == 'idle' and not status['known_external_guard_pids']: break
            if attempt == 9:
                print(json.dumps(dict(status='WAITING_FOR_IDLE', host=host, device=device,
                    completed_variants=[s['variant'] for s in summaries], latest=status))); return
            time.sleep(max(0, 60 - (time.monotonic() - before)))
        run = r'''
import json,subprocess,sys,time
from pathlib import Path
r=Path(ROOT_PATH);variant=VARIANT;directory=r/variant
if (directory/'result.json').exists():
 result=json.loads((directory/'result.json').read_text());assert result['status']=='PASS';print(json.dumps(result));sys.exit(0)
assert not directory.exists(),'Prior run effects unknown; inspect before replay'
directory.mkdir();(directory/'started.json').write_text(json.dumps({'utc':time.time(),'device':DEVICE}))
command=[str(r/'rb'),str(r/'kernel.o'),'DEVICE','REPS','SYMBOL',str(directory/'samples.csv')]
p=subprocess.run(command,capture_output=True,timeout=240,cwd=r)
(directory/'harness.stdout').write_bytes(p.stdout);(directory/'harness.stderr').write_bytes(p.stderr)
if p.returncode:raise RuntimeError(json.dumps({'phase':variant,'exit':p.returncode,'error_tail':p.stderr.decode(errors='replace').splitlines()[-4:],'verification_lines':[x for x in p.stdout.decode(errors='replace').splitlines() if 'VERIFY' in x][-3:]}))
import runpy
analyzer=runpy.run_path(str(r/'analyze.py'))
result=analyzer['export'](directory/'samples.csv',directory,variant,DEVICE,HOST_NAME,REPS,json.loads((r/'identity.json').read_text()))
summary={'status':'PASS','variant':variant,'total_us':result['stages_us']['total'],'stages_us':result['stages_us'],'trace_path':str(directory/'trace.json')}
(directory/'result.json').write_text(json.dumps(summary,indent=2));print(json.dumps(summary))
'''.replace('ROOT_PATH', repr(ROOT)).replace('VARIANT', repr(variant)).replace('HOST_NAME', repr(host))
        run = run.replace('DEVICE', str(device)).replace('REPS', str(reps)).replace('SYMBOL', '_ZN2rb10recv_blockILi' + str(mode) + 'EEEvPh')
        summaries.append(parse(guest(run, variant + '-run', timeout=275))[-1])
    pack = r'''
import hashlib,json,sys,tarfile
from pathlib import Path
r=Path(ROOT_PATH)
names=('baseline','optimized','identity.json','recv_bench_final.asc','recv_harness.cpp','analyze.py','kernel.o','rb')
files=[]
for name in names:
 p=r/name
 for f in ([p] if p.is_file() else sorted(p.rglob('*'))):
  if f.is_file():files.append({'path':str(f.relative_to(r)),'sha256':hashlib.sha256(f.read_bytes()).hexdigest(),'bytes':f.stat().st_size})
(r/'archive-manifest.json').write_text(json.dumps(files,indent=2))
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz') as archive:
 for name in (*names,'archive-manifest.json'):archive.add(r/name,arcname=name)
'''.replace('ROOT_PATH',repr(ROOT))
    payload = guest(pack, 'archive', timeout=90)
    destination = Path.home() / 'Desktop' / 'URMA技术报告' / 'megamoe' / 'recv_block_bench_20261217_5acbd76' / 'single-card'
    destination.mkdir(parents=True, exist_ok=True)
    (destination / 'single-card.tar.gz').write_bytes(payload)
    with tarfile.open(fileobj=io.BytesIO(payload), mode='r:gz') as archive:
        for member in archive.getmembers():
            assert not Path(member.name).is_absolute() and '..' not in Path(member.name).parts and not member.issym() and not member.islnk()
        archive.extractall(destination)
    for row in json.loads((destination / 'archive-manifest.json').read_text()):
        path = destination / row['path']
        assert path.stat().st_size == row['bytes'] and hashlib.sha256(path.read_bytes()).hexdigest() == row['sha256']
    manifest = [dict(path=str(p.relative_to(destination)), sha256=hashlib.sha256(p.read_bytes()).hexdigest(), bytes=p.stat().st_size)
                for p in destination.rglob('*') if p.is_file()]
    report = dict(status='PASS', scope='single-card prearrived supplied fixture; not EP64 communication latency',
        host=host, device=device, repetitions=reps, native_timer=True, trace_json_files=2,
        results=summaries, destination=str(destination), archive_sha256=hashlib.sha256(payload).hexdigest(),
        files=manifest, occupancy_health_checks=checks, npu_workload_started=True)
    (destination / 'manifest.json').write_text(json.dumps(report, indent=2))
    (saved / 'result.json').write_text(json.dumps(report, indent=2))
    print(json.dumps({k:v for k,v in report.items() if k not in ('files','occupancy_health_checks')}))


if __name__ == '__main__': main()
