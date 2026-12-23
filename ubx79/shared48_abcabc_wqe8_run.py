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
log=STAGE/('shared-abcabc-wqe8-watch-'+datetime.now().strftime('%Y%m%dT%H%M%S')+'.log')
resume=Path(__file__).with_name('shared48_abcabc_wqe8_launch.py').read_bytes()
probe=rb'''
import os, json, pathlib, fcntl, subprocess, re
from pathlib import Path
root=Path('/root/ubx79-shared48-abcabc-6551c92-LvIJl2iG')
m=root/'shared-jetty48-abcabc-wqe8-across-matrix'
case=m/'same_zone_across_4p/wqe8/tokens768'
lock=(root/'deployment.json').open()
assert json.load(lock)['revision']=='6551c92e40c857e4a1a4d7de9c6320902665d302'
locked=False
try:
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError:
    locked=True
phase=json.loads((m/'phase-state.json').read_text()) if (m/'phase-state.json').exists() else {}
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
    assert r['tokens_per_jetty_per_peer']==16 and r['tokens_per_wqe']==8 and r['wqes_per_jetty']==6
    assert r['jettys_active_per_rank']==48 and r['wqes_per_rank']==288 and r['total_send_bytes']==37748736
    assert r['tokens_per_peer']==768 and r['wqe_token_histogram_per_rank']=={'8':288}
    assert r['tokens_per_jetty']==48 and r['targets_per_jetty']==3
    assert all(a['bytes_per_round']==9437184 for a in r['per_rank'])
    assert v['artifact_sha256']=={'ubx_ep16_first_hop': '609bc2102ca1efe8d5285aa8338d1f3703d87a38db9f5ad29507a3d58713030d', 'ubx_ep16_first_hop.o': 'f497681c2a14d6cbe075984533e6d989e0bf6c2a4efa9c32946b70e117109d2b', 'ubx_clock_calibrate': '38c735e148b3b2cef9158c1ec130e9998443c3ca695ce2d6a4a3dbe30259c5c0', 'ubx_clock_wait.o': 'de7958029d60086751be0197f18931f05456ce7b6e34a3ae0caec2d24de283b8'}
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
        # 只上传本档控制脚本，验证现有主机程序、设备内核和时钟产物后再启动。
        script=Path(__file__).with_name('shared_jetty48_abcabc_wqe8_server.py')
        scp=subprocess.run(['scp','-q','-o','BatchMode=yes','-o','ConnectTimeout=10',str(script),'root@90.90.93.79:'+ROOT+'/'],capture_output=True,timeout=40)
        assert scp.returncode==0,scp.stderr[-500:]
        sent=True
        code,out,err=ssh(resume,365)
        if code==0: finish(json.loads(out.splitlines()[-1]))
        if code!=255: raise SystemExit('Runner failed: '+(err[-1100:]+out[-500:]).decode(errors='replace'))
        end=time.monotonic()+240
    if sent and last['status'] in ('idle','busy') and code!=255:
        raise SystemExit('No result after interrupted launch: '+json.dumps(last))
    time.sleep(10)
raise SystemExit('Polling budget reached: '+json.dumps(last))
