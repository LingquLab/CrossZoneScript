"""Pinned PR40 diagnostics; all full artifacts stay in the current green session."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import re
import shlex
import statistics
import tarfile
import time
import urllib.request

REVISION = '9ed05af6d18ad8af0c4ed7ac802033613019d824'
MANIFEST = {
    'deep_gemm/include/deep_gemm/mega_moe.hpp': '14cdf5b5c46cc0d0f7f7d9dd5b7478731696e4f7a7dd4fb4062ba5c3f9cab99e',
    'deep_gemm/include/deep_gemm/mega_moe_timer_device.hpp': '105ded93ed494653fa9af8e7abcd706251c5c9e155b1db465454a8e0eb50bad2',
    'deep_gemm/mega/timer.py': '2c2e6c302f6042323149ca7af471e506c131f9f2d95009718a217e26c25b928d',
    'tests/test_mega_moe.py': 'c6f558c81c0e015c24bc2daa7676be7b39fb8dde698133cf19a629da026e9a1e',
}
STAGE = '/tmp/megamoe-pr40-aiv1-' + REVISION[:7] + '/candidate'
ARCHIVE = '/tmp/megamoe-pr40-arrival-f6bfd7f/candidate-runtime.tar.gz'
ARCHIVE_SHA = 'e8fa71e81b0243af8669f324d6e0d7313945509824f2348cb1cf071377647031'
ROOT = Path('pr40-aiv1-' + REVISION[:7])
ROOT.mkdir(exist_ok=True)

# Read only this session's established SSH/inventory helper.
source = Path('ep64-ab/base-small-controller.py').read_text(encoding='utf-8')
separator = 'try:\n for step in range(2):'
assert separator in source
scope = {}
exec(source.split(separator)[0], scope)
clients = scope['clients']


def remote(node, command, timeout=30, payload=None):
    stdin, stdout, stderr = clients[node].exec_command(command, timeout=timeout)
    if payload is not None:
        stdin.channel.sendall(payload)
        stdin.channel.shutdown_write()
    body = stdout.read().decode(errors='replace')
    errors = stderr.read().decode(errors='replace')
    return stdout.channel.recv_exit_status(), body, errors


def container(node, shell, timeout=30, payload=None):
    return remote(node, 'docker exec ' + ('-i ' if payload is not None else '') +
                  'deepep_test bash -lc ' + shlex.quote(shell), timeout, payload)


# Inspect NPU host PIDs from host /proc, never from container PID namespace.
OWNER_PROBE = r'''
import json,os,sys
from pathlib import Path
rows=[]
for pid in json.loads(sys.argv[1]):
 p=Path('/proc')/str(pid)
 try:
  env=dict(entry.split(b'=',1) for entry in (p/'environ').read_bytes().split(b'\0') if b'=' in entry)
  rows.append(dict(pid=pid,tag=env.get(b'MEGAMOE_TEST_RUN_ID',b'').decode(errors='replace'),cwd=os.readlink(p/'cwd')))
 except FileNotFoundError:rows.append(dict(pid=pid,gone=True))
 except (PermissionError,OSError):rows.append(dict(pid=pid,unknown=True))
print(json.dumps(rows))
'''
# Cleanup only exact run marker + cwd, rechecking process start time before signal.
CLEANUP = r'''
import json,os,signal,sys,time
from pathlib import Path
tag,stage=sys.argv[1:]
def owned():
 result={}
 for p in Path('/proc').iterdir():
  if not p.name.isdigit():continue
  try:
   env=dict(x.split(b'=',1) for x in (p/'environ').read_bytes().split(b'\0') if b'=' in x)
   if env.get(b'MEGAMOE_TEST_RUN_ID',b'').decode()!=tag or os.readlink(p/'cwd')!=stage:continue
   result[int(p.name)]=(p/'stat').read_text().rsplit(')',1)[1].split()[19]
  except (OSError,ValueError,UnicodeError):pass
 return result
initial=owned()
for sig in (signal.SIGTERM,signal.SIGKILL):
 now=owned()
 for pid,start in initial.items():
  if now.get(pid)==start:
   try:os.kill(pid,sig)
   except ProcessLookupError:pass
 if sig==signal.SIGTERM and initial:time.sleep(3)
print(json.dumps(dict(owned_before=len(initial),owned_remaining=len(owned()))))
'''


def audit(node, tag):
    gate = scope['gate'](node)
    if gate.get('exit') or gate.get('error'):
        return dict(node=node, valid=False, reason='occupancy_probe_failed')
    pids = sorted({int(pid) for pid in re.findall(r'Process id:\s*(\d+)', gate.get('detail', ''))})
    if not pids:
        return dict(node=node, valid=True, owned=0)
    rc, body, _ = remote(node, 'python3 -c ' + shlex.quote(OWNER_PROBE) + ' ' + shlex.quote(json.dumps(pids)))
    if rc:
        return dict(node=node, valid=False, reason='host_pid_probe_failed')
    rows = json.loads(body)
    foreign = [r for r in rows if not r.get('gone') and
               (r.get('tag') != tag or r.get('cwd') != STAGE)]
    return dict(node=node, valid=not foreign, owned=sum(r.get('tag') == tag for r in rows),
                foreign_count=len(foreign))


def cleanup(node, tag):
    rc, body, _ = remote(node, 'python3 -c ' + shlex.quote(CLEANUP) + ' ' +
                         shlex.quote(tag) + ' ' + shlex.quote(STAGE), 20)
    if rc:
        return dict(node=node, failed=True)
    return dict(node=node, **json.loads(body))


PARENT='c0aaad4c25ae01a707c1e6f7b7e212118819fa7b'
PARENT_HPP='2623c51dd46664ac5875e3f457c6907710af1d69a69d960ad2c104a57258559e'
STAGES={kind:'/tmp/megamoe-pr40-aiv1-'+REVISION[:7]+'/'+kind for kind in ('parent','candidate')}
COLLECT=r'''
import csv,json,sys
from pathlib import Path
folder=Path(sys.argv[1]); result={'cases':{},'timelines':[]}
for case in sorted(folder.glob('case*_bs*_shared1')):
 bs=int(case.name.split('_bs')[1].split('_')[0]); item={'samples':{},'sends':{}}
 for p in sorted(case.glob('rank*_msprof.csv')):
  rank=int(p.name[4:8])
  with p.open() as f: rows=list(csv.DictReader(f))
  assert len(rows)==30 and [int(r['iteration']) for r in rows]==list(range(1,31))
  vals=[float(r['duration_us']) for r in rows]
  assert all(v>0 for v in vals)
  item['samples'][rank]=vals
 for p in sorted(case.glob('rank*_timer.csv')):
  rank=int(p.name[4:8]); sent=0; aiv0=0; urma=0
  with p.open() as f:
   for r in csv.DictReader(f):
    if r['family']=='AIV_COMBINE_BLOCK': sent+=int(r['rows'])
    if r['family']=='AIV_MTE_SEND_ISSUE': aiv0+=1
    if r['family']=='AIV_COMBINE_URMA_SEND': urma+=1
  item['sends'][rank]={'aiv1_rows':sent,'aiv0_scopes':aiv0,'urma_scopes':urma}
 result['cases'][bs]=item
 for p in case.glob('rank*_timeline.json'):
  r=json.loads(p.read_text());r['inputs']=json.loads(p.with_name(p.name.replace('_timeline.json','_inputs.json')).read_text());result['timelines'].append(r)
assert set(result['cases'])=={32,64,128}
assert len(result['timelines'])==8
print(json.dumps(result,separators=(',',':')))
'''
def med(v):
 v=[x for x in v if x is not None]
 return round(statistics.median(v),3) if v else None
def quantile(v,p):
 a=sorted(v);q=(len(a)-1)*p;i=int(q);f=q-i
 return round(a[i]*(1-f)+a[min(i+1,len(a)-1)]*f,3)
def pack(blobs):
 out=io.BytesIO()
 with tarfile.open(fileobj=out,mode='w:gz') as tf:
  for path,body in blobs.items():
   info=tarfile.TarInfo(path);info.size=len(body);tf.addfile(info,io.BytesIO(body))
 return out.getvalue()
def download(revision,paths):
 with urllib.request.urlopen('https://codeload.github.com/WUHUastronaut/DeepGEMM-Ascend-public/tar.gz/'+revision,timeout=90) as r:data=r.read()
 with tarfile.open(fileobj=io.BytesIO(data)) as tf:
  return {p:tf.extractfile('DeepGEMM-Ascend-public-'+revision+'/'+p).read() for p in paths}
active_tag=None
try:
 blobs=download(REVISION,MANIFEST)
 assert all(hashlib.sha256(body).hexdigest()==MANIFEST[p] for p,body in blobs.items())
 parent=download(PARENT,['deep_gemm/include/deep_gemm/mega_moe.hpp'])
 assert hashlib.sha256(next(iter(parent.values()))).hexdigest()==PARENT_HPP
 payloads={'candidate':pack(blobs),'parent':pack({**blobs,**parent})}
 manifests={'candidate':dict(MANIFEST),'parent':dict(MANIFEST,**{'deep_gemm/include/deep_gemm/mega_moe.hpp':PARENT_HPP})}
 (ROOT/'manifest.json').write_text(json.dumps({'candidate':REVISION,'parent':PARENT,'files':manifests,'decoder_revision':REVISION,'runtime':ARCHIVE_SHA}))
 def install(node):
  for kind in ('parent','candidate'):
   stage=STAGES[kind]
   checks='\n'.join('test "$(sha256sum '+shlex.quote(p)+' | cut -d " " -f1)" = '+h for p,h in manifests[kind].items())
   shell=f'''set -e
mkdir -p {stage}
cd {stage}
test "$(sha256sum {ARCHIVE} | cut -d ' ' -f1)" = {ARCHIVE_SHA}
tar xzf {ARCHIVE}
tar xzf -
{checks}
source /usr/local/Ascend/cann/set_env.sh
PYTHONPATH="$PWD${{PYTHONPATH:+:$PYTHONPATH}}" python3 -c 'import deep_gemm; print("IMPORT_OK")'
'''
   rc,body,error=container(node,shell,150,payloads[kind])
   assert rc==0 and 'IMPORT_OK' in body,('deployment_failed',node,kind)
  return node
 with ThreadPoolExecutor(8) as pool,ThreadPoolExecutor(8) as monitors:
  print('DEPLOYED',REVISION,list(pool.map(install,range(8))),flush=True)
  all_rows={}
  for idx,(label,kind,backend) in enumerate([('mem64','parent','mem'),('mem32','candidate','mem'),('urma','parent','urma')]):
   STAGE=STAGES[kind]
   tag='pr40-aiv1-'+REVISION[:7]+'-'+str(idx)+'-'+label
   folder='/dev/shm/'+tag;save=ROOT/(tag+'.json')
   assert not save.exists(),('already_saved',label)
   clean=0;deadline=time.monotonic()+1200
   while clean<2:
    gates=list(monitors.map(scope['gate'],range(8)))
    idle=[g.get('idle',-1) if g.get('exit')==0 else -1 for g in gates]
    clean=clean+1 if idle==[8]*8 else 0
    if clean==1: print('ADMISSION',label,idle,flush=True)
    if time.monotonic()>deadline:raise RuntimeError('idle window unavailable '+label)
    if clean<2:time.sleep(5)
   active_tag=tag;began=time.monotonic();print('START',tag,flush=True)
   def worker(node):
    shell=f'''set -e
source /usr/local/Ascend/cann/set_env.sh
cd {STAGE}
export PYTHONPATH="$PWD${{PYTHONPATH:+:$PYTHONPATH}}"
export MASTER_ADDR={shlex.quote(scope['nodes'][0])} MASTER_PORT={49240+idx} WORLD_SIZE=8 RANK={node}
export DG_BENCH_TOKEN_TIMELINE=1 DG_BENCH_LL_BACKEND={backend} DG_BENCH_ARRIVAL=normal MEGAMOE_TEST_RUN_ID={tag}
export DG_JIT_CACHE_DIR={STAGE}/jit ASCEND_PROCESS_LOG_PATH={folder}/ascend
mkdir -p {folder}
timeout -k 20s 550s python3 -u tests/test_mega_moe.py --num-processes 8 --hidden 5120 --intermediate-hidden 2304 --num-experts 384 --num-topk 6 --num-shared-experts 1 --activation-clamp 10 --routing balanced --num-tokens 32 64 128 --num-correctness-tests 1 --skip-baseline-timing --samples-dir {folder} --clock-align 1 --timer-warmups 1 --timer-dir {folder} >{folder}/worker.log 2>&1
'''
    rc,_,error=container(node,shell,600)
    if rc:return node,rc,None
    rc,body,_=container(node,'python3 -c '+shlex.quote(COLLECT)+' '+shlex.quote(folder),90)
    return node,rc,json.loads(body) if not rc else None
   futures=[pool.submit(worker,n) for n in range(8)];audits=[]
   while not all(f.done() for f in futures):
    snapshot=list(monitors.map(lambda n:audit(n,tag),range(8)))
    audits.append({'elapsed':round(time.monotonic()-began,1),'nodes':snapshot})
    if any(not x['valid'] for x in snapshot):
     (ROOT/(tag+'-occupancy.json')).write_text(json.dumps(audits))
     print('INVALID_OWNERSHIP',label,flush=True)
     list(monitors.map(lambda n:cleanup(n,tag),range(8)))
     raise RuntimeError('concurrent or unknown NPU ownership')
    if any(f.done() and (f.exception() is not None or f.result()[1]) for f in futures):
     list(monitors.map(lambda n:cleanup(n,tag),range(8)));break
    time.sleep(5)
   results=[f.result() for f in futures]
   (ROOT/(tag+'-occupancy.json')).write_text(json.dumps(audits))
   (ROOT/(tag+'-workers.json')).write_text(json.dumps(results))
   assert all(rc==0 for _,rc,_ in results),('worker_failure',[(n,rc) for n,rc,_ in results])
   cleaned=list(monitors.map(lambda n:cleanup(n,tag),range(8)))
   assert all(not x.get('failed') and x['owned_remaining']==0 for x in cleaned)
   active_tag=None
   parts=[p for _,_,p in results]
   rows=sorted([r for p in parts for r in p['timelines']],key=lambda r:r['rank'])
   assert [r['rank'] for r in rows]==list(range(64))
   assert all(r['backend']==backend for r in rows)
   if all_rows: assert all(a['inputs']==b['inputs'] for a,b in zip(next(iter(all_rows.values())),rows))
   if label=='mem32':
    assert all(l['stages']['aiv0_send_enter'] is None and not l['rows'] for r in rows for name,l in r['lanes'].items() if name.startswith('AIV0:'))
    assert all(name.startswith('AIV1:') for r in rows for name,l in r['lanes'].items() if l['rows'])
    for sample in range(12):assert sum(str(sample) in r['sends'] for r in rows)==1
   save.write_text(json.dumps(rows));all_rows[label]=rows
   for bs in (32,64,128):
    samples={};sends={}
    for p in parts:
     samples.update(p['cases'][str(bs)]['samples']);sends.update(p['cases'][str(bs)]['sends'])
    assert sorted(map(int,samples))==list(range(64)) and len(sends)==64
    if label=='mem32':assert all(s['aiv0_scopes']==0 and s['urma_scopes']==0 and s['aiv1_rows']==bs*6 for s in sends.values()),('row_coverage',bs)
    maxima=[max(v[i] for v in samples.values()) for i in range(30)]
    print('TIMER_OFF',label,bs,json.dumps({'p50_us':med(maxima),'p95_us':quantile(maxima,.95),'samples':30,'ranks':64}),flush=True)
   names=['weight_exit','weight_drain_complete','reduce_enter','reduce_poll_enter','shared_gate_ready','metadata_wait_enter','metadata_wait_complete','first_payload_attempt','first_output_store_issue','output_drain_complete']
   stages={n:med(r['lanes']['AIV0:0']['stages'][n] for r in rows) for n in names}
   stages['first_confirm']=med(r['first_marks'][3] for r in rows)
   stages['shared_last_fix']=med(max(l['blocks']['6']['last_fix_complete'] for name,l in r['lanes'].items() if name.startswith('AIV1:') and l['blocks']['6']['last_fix_complete'] is not None) for r in rows)
   print('BS128_TIMELINE',label,json.dumps(stages,separators=(',',':')),flush=True)
   print('DONE',label,'elapsed_s',round(time.monotonic()-began,1),'owned_remaining',0,flush=True)
  print('PAIRED_BS128_INPUTS_64_RANKS_VERIFIED',flush=True)
finally:
 if active_tag:
  with ThreadPoolExecutor(8) as pool:print('CLEANUP',list(pool.map(lambda n:cleanup(n,active_tag),range(8))),flush=True)
 for c in clients:c.close()
 scope['j'].close()
