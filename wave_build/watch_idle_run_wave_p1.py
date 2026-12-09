"""Poll the three authorized hosts every 300s, then run the BS256 P1 transport/wave matrix on one idle host."""
import concurrent.futures,datetime,json,runpy,subprocess,time
from pathlib import Path
HERE=Path(__file__).resolve().parent
SESSION='b563aca5-0ce4-4be7-b332-a335815c49c0'
state_parent=next(p for p in HERE.parents if p.name==SESSION)
monitor=state_parent/'monitoring/ep16-wave-p1-5137dd7'
monitor.mkdir(parents=True,exist_ok=False)
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CHECKER=(HERE/'check_npu_status.py').read_text()
OVERLAY=json.loads((HERE/'p1-source-overlay.json').read_text())
HOSTS=['90.90.93.81','90.90.93.79','90.90.93.188']
OLD={
 '90.90.93.81':'/root/deepep-build-validation/ep16-wave-clockfix-772ff7d-host81-bs128-v1',
 '90.90.93.79':'/root/deepep-build-validation/ep16-wave-clockfix-772ff7d-host79-bs256-v1',
 '90.90.93.188':'/root/deepep-build-validation/ep16-five-bench-f2d2240-host188-bs512-v1'}
PREFIX={};ready={};built={};selected=None
CASES=[dict(name='baseline',mode='baseline',fm='urma',wave_tokens=32)]
for fm,wave in [('urma',32),('mem',32),('urma',64),('mem',64)]:
 for mode in ['direct','4x4','reduce8','pairfold']:
  CASES.append(dict(name=mode+'-'+fm+'-w'+str(wave),mode=mode,fm=fm,wave_tokens=wave))
state=dict(status='MONITORING',interval_seconds=300,revision=OVERLAY['revision'],bs=256,cases=CASES,checks=0,device_launch=False,started_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
def save():
 state['updated_at']=datetime.datetime.now(datetime.timezone.utc).isoformat()
 (monitor/'state.json').write_text(json.dumps(state,indent=2))
def ssh(host):
 if host not in PREFIX:PREFIX[host]=find_ssh(host)
 return PREFIX[host]
def remote(host,code,label,timeout=120):
 q=subprocess.run([*ssh(host),'python3 -'],input=code,capture_output=True,text=True,timeout=timeout)
 (monitor/(label+'.stdout.log')).write_text(q.stdout)
 (monitor/(label+'.stderr.log')).write_text(q.stderr)
 return q
PROBE=r'''
import json,subprocess
inventory={'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':HOST,'ssh':'local'}]}
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(inventory),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3)
d=json.loads(q.stdout)['environments'][0]
print(json.dumps(dict(host=HOST,status=d['status'],devices=d['devices']),separators=(',',':')))
'''
def probe(host):
 try:
  q=remote(host,'HOST='+repr(host)+'\nCHECKER='+repr(CHECKER)+'\n'+PROBE,'occupancy-'+host,90)
  assert q.returncode==0
  return json.loads(q.stdout)
 except Exception as exc:return dict(host=host,status='indeterminate',error_type=type(exc).__name__)
def ensure_build(host):
 if host in built:return built[host]
 suffix=host.rsplit('.',1)[1]
 build_root='/root/deepep-build-validation/ep16-wave-p1-build-5137dd7-host'+suffix+'-v1'
 build=dict(host=host,root=build_root,old=OLD[host])
 if host=='90.90.93.188':
  donor='/root/deepep-build-validation/ep16-compact11-sdk-4e32ddc-host81-v1/project/third-party/shmem/install/shmem'
  q=subprocess.run([*ssh('90.90.93.81'),'tar -C '+donor+' -czf - .'],capture_output=True,timeout=180)
  assert q.returncode==0 and 0<len(q.stdout)<256*(1<<20),'Private SDK transfer source failed'
  sdk=build_root+'-sdk'
  upload=subprocess.run([*ssh(host),'mkdir '+sdk+' && tar -xzf - -C '+sdk],input=q.stdout,capture_output=True,timeout=180)
  assert upload.returncode==0,'Fresh private SDK transfer failed; inspect saved state'
  build['sdk']=sdk
 state.update(status='PREPARING',preparing_host=host,build_root=build_root);save()
 code='BUILD='+repr(build)+'\nOVERLAY='+repr(OVERLAY)+'\n'+(HERE/'prepare_wave_p1_remote.py').read_text()
 q=remote(host,code,'prepare-'+suffix,2400)
 assert q.returncode==0,'Candidate preparation failed; inspect saved build receipt'
 assert json.loads(q.stdout)['status']=='PREPARED'
 built[host]=build_root
 return build_root
def prepare(host):
 suffix=host.rsplit('.',1)[1]
 root='/root/deepep-build-validation/ep16-wave-p1-auto-5137dd7-host'+suffix+'-bs256-v1'
 build_root=ensure_build(host)
 code='ROOT='+repr(root)+'\nBUILD_ROOT='+repr(build_root)+'\nREV='+repr(OVERLAY['revision'])+'\n'+r'''
import json
from pathlib import Path
build=Path(BUILD_ROOT);root=Path(ROOT)
p=json.loads((build/'prepare-receipt.json').read_text())
assert p['status']=='PREPARED' and p['revision']==REV and p['plan_abi']==2
assert not root.exists(),'Benchmark root exists; inspect saved receipt without replay'
root.mkdir();config=json.loads((build/'config.json').read_text());config.update(root=str(root),bs=256)
(root/'config.json').write_text(json.dumps(config,indent=2))
p.update(root=str(root),bs=256,device_launch=False,runtime_reused_from=str(build))
(root/'prepare-receipt.json').write_text(json.dumps(p,indent=2))
print(json.dumps(dict(status='PREPARED',root=str(root),host=config['host'],revision=REV,device_launch=False)))
'''
 q=remote(host,code,'benchmark-prepare-'+suffix)
 assert q.returncode==0,'Benchmark preparation failed; inspect saved evidence'
 return root
save();deadline=time.monotonic()+86400;next_check=time.monotonic()
try:
 # Compile the new pipeline on the previously qualified .79 host without NPU use.
 ensure_build('90.90.93.79')
 while time.monotonic()<deadline:
  while time.monotonic()<next_check:time.sleep(min(30,max(0,next_check-time.monotonic())))
  check_start=time.monotonic();next_check=check_start+300
  with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:views=list(pool.map(probe,HOSTS))
  state.update(status='MONITORING',checks=state['checks']+1,last_occupancy=views);save()
  with (monitor/'occupancy-history.jsonl').open('a') as f:f.write(json.dumps(dict(at=state['updated_at'],environments=views))+'\n')
  idle=[v['host'] for v in views if v['status']=='idle']
  candidates=[selected] if selected in idle else ([] if selected else idle)
  if not candidates:continue
  host=candidates[0]
  if host not in ready:ready[host]=prepare(host)
  root=ready[host];state.update(status='ADMITTING_AND_TESTING',selected_host=host,benchmark_root=root);save()
  code='ROOT='+repr(root)+'\nCASES='+repr(CASES)+'\nCHECKER='+repr(CHECKER)+'\n'+(HERE/'remote_run_wave_p1_matrix.py').read_text()
  q=remote(host,code,'benchmark-'+host.rsplit('.',1)[1]+'-check-'+str(state['checks']),18000)
  result=json.loads(q.stdout)
  for value in result.get('correctness',{}).values():value.pop('model_errors',None)
  state['benchmark']=result;state['device_launch']=state['device_launch'] or result.get('device_launch',False);save()
  if result.get('device_launch'):selected=host
  if result['status']=='WAITING_FOR_IDLE':
   next_check=max(check_start+300,time.monotonic());continue
  if q.returncode==0 and result['status']=='PASS':
   state['status']='PASS';save();break
  state['status']='TEST_INCOMPLETE';save();break
 else:state['status']='MONITORING_BUDGET_EXPIRED';save()
except Exception as exc:
 state.update(status='FAIL',error_type=type(exc).__name__);save()
report=dict(status=state['status'],monitor_path=str(monitor),interval_seconds=300,checks=state['checks'],revision=state['revision'],bs=256,selected_host=state.get('selected_host'),device_launch=state['device_launch'],last_occupancy=state.get('last_occupancy'),benchmark=state.get('benchmark'),error_type=state.get('error_type'))
assert len(json.dumps(report).encode())<40000
print(json.dumps(report,separators=(',',':')))
raise SystemExit(0 if state['status']=='PASS' else 1)
