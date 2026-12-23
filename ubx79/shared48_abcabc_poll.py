"""等待占用释放时每次只读检查。确认未开始时仅提交一次 ABCABC。"""
import json
import subprocess
import time
from pathlib import Path
from datetime import datetime
from shared_jetty48_abcabc_wqe16_run import SSH, STAGE, REVISION

ROOT='/root/ubx79-shared48-abcabc-6551c92-LvIJl2iG'
state=json.loads((STAGE/'shared-jetty48-abcabc-wqe16-deploy-state.json').read_text())
assert state['remote']==ROOT and state['revision']==REVISION
log=STAGE/('shared-abcabc-watch-'+datetime.now().strftime('%Y%m%dT%H%M%S')+'.log')
resume=Path(__file__).with_name('shared48_abcabc_resume_server.py').read_bytes()
probe=rb'''
import os, json, pathlib, fcntl, subprocess, re
from pathlib import Path
root=Path('/root/ubx79-shared48-abcabc-6551c92-LvIJl2iG')
m=root/'shared-jetty48-abcabc-wqe16-across-matrix'
case=m/'same_zone_across_4p/wqe16/tokens1536'
lock=(root/'deployment.json').open()
assert json.load(lock)['revision']=='6551c92e40c857e4a1a4d7de9c6320902665d302'
locked=False
try:
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError:
    locked=True
phase=json.loads((m/'phase-state.json').read_text())
active=[]
for p in Path('/proc').glob('[0-9]*/cmdline'):
    try:
        if str(root).encode() in p.read_bytes(): active.append(int(p.parent.name))
    except (FileNotFoundError,ProcessLookupError,PermissionError): pass
attempts=sorted(case.glob('attempt-*'))
s=dict(locked=locked,active=active[:6],phase=phase.get('state'),attempts=len(attempts))
if locked or active or any(Path('/proc',str(phase[k])).exists() for k in ('pid','phase_pid','controller_pid') if phase.get(k)):
    s['status']='active'
elif (case/'result.json').is_file():
    v=json.loads((case/'result.json').read_text())
    s.update(status='complete',result=dict(requested_case_passed=True,revision=v['revision'],workspace=str(root),
        artifact_sha256=json.loads((root/'build-artifacts.json').read_text()),reused_verified_build=True,cases=[v]))
elif attempts or (m/'current-attempt.json').exists() or (m/'verified-results.json').exists():
    s['status']='incomplete'
    if attempts:
        a=attempts[-1]
        receipt=json.loads((a/'receipt.json').read_text()) if (a/'receipt.json').exists() else {}
        s.update(receipt=receipt.get('state'),exit=receipt.get('exit_code'),attempt=a.name,
                 timings=len(list(a.rglob('*.timings.jsonl'))),summaries=len(list(a.rglob('summary.json'))))
else:
    busy={}
    for device in [0,4,8,12]:
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],timeout=6,capture_output=True,text=True)
        assert p.returncode==0
        pids=re.findall(r'Process id\s*:\s*(\d+)',p.stdout)
        assert pids or 'No process in device' in p.stdout
        if pids:
            busy[device]=[]
            for pid in pids[:5]:
                try: name=Path(os.readlink('/proc/'+pid+'/exe')).name
                except OSError: name='exited'
                busy[device].append([int(pid),name])
    s.update(status='busy' if busy else 'idle',busy=busy)
print(json.dumps(s))
'''

def ssh(script,timeout):
    try:
        p=subprocess.run(SSH+['root@90.90.93.79','python3 -B -u -'],input=script,capture_output=True,timeout=timeout)
    except subprocess.TimeoutExpired:
        return 255,b'',b'SSH timeout'
    with log.open('ab') as out:
        out.write(p.stdout+p.stderr+b'\n')
    return p.returncode,p.stdout,p.stderr

def finish(v):
    assert v['revision']==REVISION and v['workspace']==ROOT and v['requested_case_passed']
    assert len(v['cases'])==1
    r=v['cases'][0]
    assert r['revision']==REVISION and r['sq_order']=='ABCABC' and r['shared_jetty']
    assert r['path']=='same_zone_across_4p' and r['metric']=='doorbell_to_tail_cqe_poll'
    assert r['payload_verified'] and r['worker_exit_checked'] and r['queue_alias_verified']
    assert r['tokens_per_jetty_per_peer']==32 and r['tokens_per_wqe']==16 and r['wqes_per_jetty']==6
    assert r['jettys_active_per_rank']==48 and r['wqes_per_rank']==288 and r['total_send_bytes']==75497472
    assert r['measured']==50 and r['warmup']==10 and [a['device'] for a in r['per_rank']]==[0,4,8,12]
    assert 0<r['cqe_spread_ratio']['mean']<1
    assert len(json.dumps(v))<12000
    print(json.dumps(v))
    raise SystemExit(0)

end=time.monotonic()+530
sent=False
errors=0
last={}
while time.monotonic()<end:
    code,out,err=ssh(probe,38)
    if code==255:
        errors+=1
        if errors>=4: raise SystemExit('SSH status probes failed repeatedly: '+err[-300:].decode(errors='replace'))
        time.sleep(10)
        continue
    if code: raise SystemExit('Status query failed: '+err[-700:].decode(errors='replace'))
    errors=0
    last=json.loads(out.splitlines()[-1])
    if last['status']=='complete': finish(last['result'])
    if last['status']=='incomplete': raise SystemExit('Partial attempt, stopped: '+json.dumps(last))
    if last['status']=='idle' and not sent:
        sent=True
        code,out,err=ssh(resume,365)
        if code==0: finish(json.loads(out.splitlines()[-1]))
        if code!=255: raise SystemExit('Runner failed: '+(err[-1100:]+out[-500:]).decode(errors='replace'))
        end=time.monotonic()+240
    if sent and last['status'] in ('idle','busy') and code!=255:
        raise SystemExit('No result after interrupted launch: '+json.dumps(last))
    time.sleep(10)
raise SystemExit('Polling budget reached: '+json.dumps(last))
