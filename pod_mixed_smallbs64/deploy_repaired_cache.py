"""Deploy repaired cache to tmpfs and certify recovery of the exact blocked-JIT run."""
import base64
import hashlib
import json
from pathlib import Path
import prepare_memory_global_retry as memory
from prepare import jump
import repair_smallbs_cache as repair

PRIOR_RUN='20261215T004343085496Z-m128-bs32-baseline-prestarted'

def files():
 result=memory.files();cache=memory.cfg.ROOT+'/artifacts/m128-jit'
 result['constants.py']+='\nKERNEL_CACHES='+repr({'m128':cache})+'\n'
 result['launch.py']='from constants import KERNEL_CACHES\n'+result['launch.py']
 assert "DG_JIT_CACHE_DIR=str(task/'jit')," in result['launch.py']
 result['launch.py']=result['launch.py'].replace("DG_JIT_CACHE_DIR=str(task/'jit'),","DG_JIT_CACHE_DIR=KERNEL_CACHES[branch],")
 source='from constants import KERNEL_CACHES\nimport re\n'+result['verify_server.py']
 source=source.replace("ready=json.loads((task/'jit/prepared.json').read_text())","cache=Path(KERNEL_CACHES[branch]);ready=json.loads((cache/'prepared.json').read_text())")
 source=source.replace("folder=task/'jit/cache'/entry['entry']","folder=cache/'cache'/entry['entry']")
 source=source.replace("DG_JIT_CACHE_DIR=str(task/'jit'),","DG_JIT_CACHE_DIR=str(cache),")
 source=source.replace("   if 'bs' in entry:","""   if 'bs' in entry:
    assert entry['interleave_nz']==(entry['bs']<=32) and entry['low_latency'] is True
    arguments=re.search(r'mega_moe_impl<([^>]+)>',(folder/'kernel.asc').read_text())[1].split(',')
    assert len(arguments)==19 and arguments[13].strip()==str(entry['bs']<=32).lower()
""")
 result['verify_server.py']=source
 return result

PROOF=r'''import hashlib,json,pathlib
folder=pathlib.Path(PREVIOUS_ROOT)/'runtime/results'/PRIOR_RUN_VALUE;rows=[]
for rank in range(NODE_VALUE*8,(NODE_VALUE+1)*8):
 p=folder/('rank'+format(rank,'04d')+'-error.txt');text=p.read_text() if p.is_file() else ''
 rows.append(dict(rank=rank,blocked_jit_exit78='command failed with exit code 78' in text and 'NPU test: compilation disabled' in text,trace_sha256=hashlib.sha256(text.encode()).hexdigest()))
print(json.dumps(rows))
'''

def source():
 assets={n:dict(data=base64.b64encode(s.encode()).decode(),sha256=hashlib.sha256(s.encode()).hexdigest()) for n,s in files().items()}
 extract=r'''import hashlib,json,pathlib,tarfile
root=pathlib.Path(TASK_ROOT);cache=root/'artifacts/m128-jit';archive=root/'repaired-jit.tar.gz'
assert hashlib.sha256(archive.read_bytes()).hexdigest()==EXPECTED_SHA
assert not cache.exists(),'Inspect prior cache extraction before replay'
cache.mkdir(parents=True)
with tarfile.open(archive) as source:
 for m in source:
  p=pathlib.Path(m.name);assert not p.is_absolute() and '..' not in p.parts and not m.issym() and not m.islnk()
 source.extractall(cache,filter='data')
data=json.loads((cache/'prepared.json').read_text());assert len(data['entries'])==8 and data['cache_repair']['source_modified'] is False
for entry in data['entries']:assert hashlib.sha256((cache/'cache'/entry['entry']/'kernel.o').read_bytes()).hexdigest()==entry['sha256']
print(json.dumps(dict(cache_ready=True)))
'''
 host=r'''import base64,hashlib,json,pathlib,subprocess
root=pathlib.Path(TASK_ROOT);container=CONTAINER_VALUE
p=subprocess.run(['docker','inspect',container],capture_output=True,text=True,timeout=15);assert p.returncode==0
item=json.loads(p.stdout)[0];assert item['Id']==EXPECTED_ID and item['State']['Running'] and item['HostConfig']['NetworkMode']=='host'
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 try:args=(p/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
 except OSError:continue
 assert not any(str(root/'runtime'/name) in args for name in ['worker.py','launch.py','lease.py']),'New task processes active'
archive=root/'repaired-jit.tar.gz';assert hashlib.sha256(archive.read_bytes()).hexdigest()==EXPECTED_SHA
for name,entry in ASSETS_VALUE.items():(root/'runtime'/name).write_bytes(base64.b64decode(entry['data']))
for path in [archive,*[root/'runtime'/name for name in ASSETS_VALUE]]:
 digest=hashlib.sha256(path.read_bytes()).hexdigest();probe='import pathlib,hashlib;p=pathlib.Path('+repr(str(path))+');print(hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "missing")'
 p=subprocess.run(['docker','exec',container,'python3','-B','-c',probe],capture_output=True,text=True,timeout=15);assert p.returncode==0
 if p.stdout.strip()!=digest:
  p=subprocess.run(['docker','cp',str(path),container+':'+str(path)],capture_output=True,text=True,timeout=30);assert p.returncode==0,p.stderr[-700:]
p=subprocess.run(['docker','exec','-i',container,'python3','-B','-'],input=EXTRACT_SOURCE,capture_output=True,text=True,timeout=35);assert p.returncode==0,p.stderr[-1600:]
p=subprocess.run(['docker','exec',container,'bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 -B '+str(root/'runtime/verify_server.py')],capture_output=True,text=True,timeout=150)
assert p.returncode==0,p.stderr[-2000:]+' '+p.stdout[-600:]
result=json.loads(p.stdout);assert result['pass_'] and result['npu_initialized'] is False
result.update(host=HOST_VALUE,container=container,container_id=item['Id']);print(json.dumps(result))
'''.replace('ASSETS_VALUE',repr(assets))
 proof=PROOF.replace('PREVIOUS_ROOT',repr(memory.setup.PREVIOUS_ROOT)).replace('PRIOR_RUN_VALUE',repr(PRIOR_RUN))
 return r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import fcntl,hashlib,json,pathlib,subprocess
root=pathlib.Path(MEMORY_ROOT_VALUE);old=pathlib.Path(PREVIOUS_ROOT_VALUE)
ready=json.loads((root/'offline-state.json').read_text());repair=json.loads((pathlib.Path(BUILD_ROOT_VALUE)/'repair-result.json').read_text())
assert ready['pass_'] and repair['pass_'] and repair['commit']==ready['commits']['m128']
assert datetime.now(timezone.utc)<datetime.fromisoformat(ready['deadline_utc'])
assert not (root/'benchmark-state.json').exists(),'Existing run must be recovered before cache mutation'
lock=open('/tmp/podc-m128-environment-smoke-948612e9.lock','a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
state=json.loads((old/'benchmark-state.json').read_text());active=state['active_case'];assert active['run_id']==PRIOR_RUN_ID
classification=active.get('classification',{});assert classification.get('kernel_launch_requested') is False and classification.get('completed_kernel_rank_count')==0
assert len(active['cleanup'])==8 and all(not n['active_task_processes'] for n in active['cleanup'])
def prove(item):
 node,host=item;container=OLD_CONTAINERS[host]
 probe=PROOF_SOURCE.replace('NODE_VALUE',str(node))
 wrapper='import subprocess;subprocess.run('+repr(['docker','exec','-i',container,'python3','-B','-'])+',input='+repr(probe)+',text=True,check=True,timeout=15)'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=wrapper,capture_output=True,text=True,timeout=25);assert p.returncode==0,p.stderr[-700:]
 return dict(host=host,ranks=json.loads(p.stdout))
with ThreadPoolExecutor(max_workers=8) as pool:proof=list(pool.map(prove,enumerate(state['selected_hosts'])))
ranks=[r for host in proof for r in host['ranks']]
assert len(ranks)==64 and all(r['blocked_jit_exit78'] for r in ranks),'A prior rank has another fault; do not certify automatic cache recovery'
with (root/'cache-deployment-once.json').open('x') as stream:json.dump(dict(archive_sha256=repair['archive_sha256'],prior_run_id=PRIOR_RUN_ID),stream)
archive=pathlib.Path(repair['archive']);assert hashlib.sha256(archive.read_bytes()).hexdigest()==repair['archive_sha256']
hosts=list(dict.fromkeys(h for group in ready['prepared_groups'].values() for h in group));expected={n['host']:n['container_id'] for n in ready['nodes'] if n['pass_']}
extract=EXTRACT_CODE.replace('TASK_ROOT',repr(str(root))).replace('EXPECTED_SHA',repr(repair['archive_sha256']))
def one(host):
 try:
  p=subprocess.run(['scp','-o','BatchMode=yes',str(archive),'root@'+host+':'+str(root/'repaired-jit.tar.gz')],capture_output=True,text=True,timeout=50);assert p.returncode==0,p.stderr[-600:]
  code=HOST_CODE.replace('TASK_ROOT',repr(str(root))).replace('CONTAINER_VALUE',repr(CONTAINERS_VALUE[host])).replace('EXPECTED_ID',repr(expected[host])).replace('EXPECTED_SHA',repr(repair['archive_sha256'])).replace('HOST_VALUE',repr(host)).replace('EXTRACT_SOURCE',repr(extract))
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=code,capture_output=True,text=True,timeout=300);assert p.returncode==0,p.stderr[-2100:]
  return json.loads(p.stdout)
 except Exception as exc:return dict(host=host,pass_=False,error=str(exc)[-2200:])
with ThreadPoolExecutor(max_workers=4) as pool:nodes=list(pool.map(one,hosts))
result=dict(stage='repaired_cache_deployed',pass_=all(n['pass_'] for n in nodes),nodes=nodes,archive_sha256=repair['archive_sha256'],deadline_utc=ready['deadline_utc'],prior_run_id=PRIOR_RUN_ID,npu_initialized=False,resources_reserved=False)
(root/'cache-deployment-result.json').write_text(json.dumps(result,indent=2))
if result['pass_']:
 (root/'offline-before-cache-repair.json').write_text(json.dumps(ready,indent=2))
 assets=ASSETS_VALUE
 for name,entry in assets.items():(root/'runtime'/name).write_bytes(__import__('base64').b64decode(entry['data']))
 ready.update(runtime_hashes={n:e['sha256'] for n,e in assets.items()},cache_repair_archive_sha256=repair['archive_sha256'],cache_root=str(root/'artifacts/m128-jit'),cache_repair_verified_hosts=len(nodes))
 (root/'offline-state.json').write_text(json.dumps(ready,indent=2))
 certificate=dict(prior_run_id=PRIOR_RUN_ID,blocked_exit_code=78,verified_rank_count=64,source_modified=False,native_sha256=repair['native_sha256'],archive_sha256=repair['archive_sha256'],native_cache_key_check='PASS',rank_proof=proof)
 (root/'cache-repair-certificate.json').write_text(json.dumps(certificate,indent=2))
print(json.dumps(result))
'''.replace('MEMORY_ROOT_VALUE',repr(memory.cfg.ROOT)).replace('PREVIOUS_ROOT_VALUE',repr(memory.setup.PREVIOUS_ROOT)).replace('BUILD_ROOT_VALUE',repr(repair.BUILD)).replace('PRIOR_RUN_ID',repr(PRIOR_RUN)).replace('OLD_CONTAINERS',repr(memory.cfg.CONTAINERS)).replace('PROOF_SOURCE',repr(proof)).replace('EXTRACT_CODE',repr(extract)).replace('HOST_CODE',repr(host)).replace('CONTAINERS_VALUE',repr(memory.cfg.CONTAINERS)).replace('ASSETS_VALUE',repr(assets))

if __name__=='__main__':
 result=jump(source(),1050)
 (memory.setup.prepare.WORK/'cache-deployment-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 print(json.dumps(result));raise SystemExit(0 if result['pass_'] else 1)
