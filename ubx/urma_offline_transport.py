"""Analyze saved eight-token samples and compare SSH clients without NPU work."""
import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

ANALYZE=r'''
import hashlib,json,statistics
from pathlib import Path
from decimal import Decimal,localcontext
root=Path('/root/urma-rootinfo79-vda9LT/within_4p/within_4p/tokens8')
def dist(v):return {'min':min(v),'mean':statistics.mean(v),'median':statistics.median(v),'max':max(v)}
allrows=[];starts=[];ends=[];rank_stats=[];targets=None;hashes=[]
for rank in range(4):
    path=root/f'rank{rank}.timings.jsonl';raw=path.read_bytes();rows=[json.loads(x) for x in raw.splitlines()]
    assert [r['round'] for r in rows]==list(range(60))
    model=json.loads((root/f'rank{rank}.timings.jsonl.clock.json').read_bytes())
    assert (model['rank'],model['state'],model['frequency'])==(rank,2,1000000000)
    for row in rows:
        assert row.get('token_bytes',4096)==4096
        cores=row['cores'];dbs=row['doorbells']
        assert len(cores)==len(dbs)==8
        assert min(c[0] for c in cores)==row['issue_begin']
        assert max(c[1] for c in cores)==row['drain_end']
        assert all(0<a<db<b for (a,b),db in zip(cores,dbs))
        assert 0<row['clock_deadline']<=row['issue_begin']
    times=[r['clock_target'] for r in rows]
    if targets is None:targets=times
    else:assert targets==times
    rows=rows[10:];duration=[(r['drain_end']-r['issue_begin'])/1000 for r in rows]
    wqe=[max(db-a for (a,b),db in zip(r['cores'],r['doorbells']))/1000 for r in rows]
    cq=[max(b-db for (a,b),db in zip(r['cores'],r['doorbells']))/1000 for r in rows]
    rank_stats.append({'device':rank,'duration_us':dist(duration),'payload_GBs':dist([98304/t/1000 for t in duration]),'max_core_wqe_to_doorbell_us':dist(wqe),'max_core_doorbell_to_cqe_us':dist(cq)})
    with localcontext() as c:
        c.prec=40
        def corrected(cycle):return Decimal(cycle)+Decimal(str(model['offset']))+Decimal(str(model['rate']))*(cycle-model['anchor'])
        starts.append([corrected(r['issue_begin']) for r in rows]);ends.append([corrected(r['drain_end']) for r in rows])
    hashes.append({'rank':rank,'sha256':hashlib.sha256(raw).hexdigest()})
window=[float(max(e)-min(b))/1000 for b,e in zip(zip(*starts),zip(*ends))]
skew=[float(max(s)-min(s))/1000 for s in zip(*starts)]
out={'saved_only':True,'npu_workload_launched':False,'path':'within_4p','tokens_per_peer':8,'token_bytes':4096,'warmup':10,'measured':50,'bytes_per_rank_per_round':98304,'total_bytes_per_round':393216,'timing_checks_passed':True,'payload_verification_confirmed':False,'process_clean_exit_confirmed':False,'per_rank':rank_stats,'system_duration_us':dist(window),'system_payload_GBs':dist([393216/t/1000 for t in window]),'start_skew_us':dist(skew),'timing_hashes':hashes}
print(json.dumps(out,separators=(',',':')))
'''
opts=['-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
ssh=shutil.which('ssh');assert ssh
p=subprocess.run([ssh,*opts,'root@90.90.93.79','python3','-'],input=ANALYZE,text=True,capture_output=True,timeout=60)
assert p.returncode==0,'saved sample analysis failed; evidence remains local'
analysis=json.loads(p.stdout)
probe="import time\nprint('PROBE_START',flush=True)\nfor i in range(6):\n time.sleep(6)\n print('ALIVE',flush=True)\nprint('PROBE_OK',flush=True)\n"
clients=[('git_ssh',ssh)]
native=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
if native.is_file() and native.resolve()!=Path(ssh).resolve():clients.append(('windows_openssh',str(native)))
def check(client):
    label,executable=client;t=time.monotonic()
    try:
        p=subprocess.run([executable,*opts,'root@90.90.93.79','python3','-'],input=probe,text=True,capture_output=True,timeout=60)
        return {'client':label,'exit_code':p.returncode,'duration_s':round(time.monotonic()-t,2),'alive_messages':p.stdout.splitlines().count('ALIVE'),'complete':p.returncode==0 and p.stdout.splitlines()[-1:] == ['PROBE_OK'],'stderr_tail':p.stderr[-300:]}
    except subprocess.TimeoutExpired:return {'client':label,'timeout':True,'duration_s':round(time.monotonic()-t,2)}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:probes=list(pool.map(check,clients))
report={'saved_measurement':analysis,'ssh_probes':probes,'native_client_available':native.is_file()}
s=json.dumps(report,ensure_ascii=True,separators=(',',':'))
assert len(json.dumps({'summary':s,'envelope':'x'*1500}).encode())<18000
Path('urma-eight-token-offline-and-ssh.json').write_text(s)
print(s)
