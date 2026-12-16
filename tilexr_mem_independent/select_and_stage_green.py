"""Find an available authorized pair, stage the native TileXR binary, inspect baseline prerequisites."""
import base64
import json
import os
from pathlib import Path
import sys
import time

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump

destination=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
prep=json.loads((destination/'prepare-v1.json').read_text(encoding='utf-8'))
assert prep['build']['revision']=='f97c02867c450c66318ab9046a62079ff6f4c113' and prep['build']['status']=='PREPARED'
scan64=base64.b64encode((folder.parent/'ep_transport_direction/scan_available_node.py').read_bytes()).decode()
deploy64=base64.b64encode((folder/'deploy_node.py').read_bytes()).decode()
details64=base64.b64encode((folder/'runtime_details_node.py').read_bytes()).decode()
remote='''import base64,concurrent.futures,itertools,json,shlex,subprocess,time
from datetime import datetime,timezone
from pathlib import Path
stage=Path('/dev/shm/tilexr-independent-mem-select-4abdd6b8-v1');stage.mkdir(exist_ok=False)
scan64=SCAN64
deploy64=DEPLOY64
details64=DETAILS64

def ssh(suffix,command,**kwargs):
 return subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-o','ConnectionAttempts=1',
  '-p','2222' if suffix==53 else '22','root@7.248.102.'+str(suffix),command],**kwargs)
def pod(suffix):return 'pod1' if suffix<=56 else 'pod0' if suffix<=64 else 'pod2'
def scan(suffix):
 code='import base64;exec(base64.b64decode('+repr(scan64)+'))'
 p=ssh(suffix,'python3 -c '+shlex.quote(code)+' '+str(suffix),capture_output=True,text=True,timeout=145)
 if p.returncode:return dict(suffix=suffix,host='7.248.102.'+str(suffix),query_exit=p.returncode,pod=pod(suffix))
 row=json.loads(p.stdout);row.update(suffix=suffix,pod=pod(suffix),port=2222 if suffix==53 else 22)
 return row
started=time.monotonic();pair=None;rounds=0
while time.monotonic()-started<300:
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(scan,range(53,69)))
 rounds+=1
 eligible=[]
 for row in rows:
  if row.get('occupancy')!='idle':continue
  candidates=[c for c in row.get('test_containers',[]) if c.get('probe_exit')==0 and c.get('sdk_env') and
   c.get('device_nodes')==list(range(8))]
  if candidates:
   chosen=sorted(candidates,key=lambda c:(not c['sdk'].endswith('P257'),c['container']))[0]
   eligible.append(dict(row,runtime=chosen))
 pairs=[p for p in itertools.combinations(eligible,2) if p[0]['pod']==p[1]['pod'] and p[0]['runtime']['sdk']==p[1]['runtime']['sdk']]
 pairs.sort(key=lambda p:(not all(x['runtime']['sdk'].endswith('P257') for x in p),
   not {x['suffix'] for x in p}=={57,58},p[0]['suffix'],p[1]['suffix']))
 record=dict(phase='PAIR_SELECTED' if pairs else 'WAITING_PAIR',checked_at=datetime.now(timezone.utc).isoformat(),
  npu_started=False,rounds=rounds,hosts=rows)
 (stage/'status.json').write_text(json.dumps(record,indent=2))
 if pairs:pair=list(pairs[0]);break
 time.sleep(15)
if pair is None:
 record.update(phase='WAITING_IDLE_WINDOW_ENDED',benchmark_started=False,
  idle_without_test_container=[r['host'] for r in rows if r.get('occupancy')=='idle' and
   not any(c.get('probe_exit')==0 and c.get('sdk_env') and c.get('device_nodes')==list(range(8)) for c in r.get('test_containers',[]))])
 (stage/'result.json').write_text(json.dumps(record,indent=2));print(json.dumps(record));raise SystemExit(0)
# The export loads no runtime; it packages the already compiled private install.
export="""import json,sys,tarfile
from pathlib import Path
root=Path('/dev/shm/tilexr-independent-mem-4abdd6b8-v1')
r=json.loads((root/'prepare.json').read_text());assert r['status']=='PREPARED' and r['build_exit']==0
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz',dereference=True) as archive:
 for name in ['install','prepare.json','source-revision.txt']:archive.add(root/name,arcname=name)
"""
p=ssh(57,'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -',input=export.encode(),capture_output=True,timeout=65)
assert p.returncode==0,'Native bundle export failed'
bundle=p.stdout;(stage/'bundle.tgz').write_bytes(bundle)
def prepare(row):
 suffix=row['suffix'];runtime=row['runtime']
 code='import base64;exec(base64.b64decode('+repr(deploy64)+'))'
 command=shlex.join(['docker','exec','-i',runtime['container'],runtime['executable'],'-c',code])
 p=ssh(suffix,command,input=bundle,capture_output=True,timeout=80)
 (stage/('deploy-%d.stdout.log'%suffix)).write_bytes(p.stdout);(stage/('deploy-%d.stderr.log'%suffix)).write_bytes(p.stderr)
 try:deployment=json.loads(p.stdout)
 except ValueError:deployment=dict(status='MISSING_RECEIPT',remote_exit=p.returncode)
 code='import base64;exec(base64.b64decode('+repr(details64)+'))'
 p=ssh(suffix,'python3 -c '+shlex.quote(code)+' '+str(suffix)+' '+shlex.quote(runtime['container']),capture_output=True,text=True,timeout=65)
 (stage/('details-%d.stdout.log'%suffix)).write_text(p.stdout);(stage/('details-%d.stderr.log'%suffix)).write_text(p.stderr)
 try:details=json.loads(p.stdout)
 except ValueError:details=dict(query_exit=p.returncode)
 return dict(host=row['host'],suffix=suffix,port=row['port'],container=runtime['container'],python=runtime['executable'],
  pod=row['pod'],deployment=deployment,details=details)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(prepare,pair))
record.update(phase='PREPARED_PAIR' if all(n['deployment'].get('status')=='PREPARED' for n in nodes) else 'PREPARE_FAILED',
 selected=nodes,benchmark_started=False)
(stage/'result.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
if record['phase']=='PREPARE_FAILED':raise SystemExit(1)
'''.replace('SCAN64',repr(scan64)).replace('DEPLOY64',repr(deploy64)).replace('DETAILS64',repr(details64))
compile(remote,'select-and-stage-native','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=710))
# Search only bounded, plausibly relevant local artifacts. Paths/flags suffice for the next identity check.
baseline=[];visited=0;deadline=time.monotonic()+12
for directory,dirs,files in os.walk(destination.parent):
    visited+=1
    dirs[:]=[d for d in dirs if d not in {'.git','site','src','raw','__pycache__'}]
    if visited>5000 or time.monotonic()>deadline:break
    for name in files:
        p=Path(directory)/name
        if p.suffix.lower() not in {'.json','.log','.txt','.md'} or not any(w in str(p).lower() for w in ('hccl','baseline','qualification')):continue
        try:
            if p.stat().st_size>2*1024*1024:continue
            text=p.read_text(encoding='utf-8',errors='replace')[:65536]
        except OSError:continue
        if 'all_reduce_test' in text or 'aiv_only' in text:
            baseline.append(dict(path=str(p),aiv_only='aiv_only' in text,official_binary_named='all_reduce_test' in text))
        if len(baseline)>=24:break
    if len(baseline)>=24:break
record['windows_baseline_candidates']=baseline
path=destination/'selected-pair-v1.json'
path.write_text(json.dumps(record,indent=2),encoding='utf-8')
# Keep the full inventory green-local and export only the state needed for selecting a run.
record['hosts']=[{k:r[k] for k in ('host','pod','port','occupancy','query_exit') if k in r} for r in record.get('hosts',[])]
record['evidence_saved']=str(path)
print(json.dumps(record))
