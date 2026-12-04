import hashlib,json,os,re,signal,subprocess,time
from pathlib import Path
app=Path('/root/hccl_alltoall');source=app/'run.py'
assert hashlib.sha256(source.read_bytes()).hexdigest()==expected_sha
folder=app/'performance-diagnosis'/campaign_id
folder.mkdir(mode=0o700,parents=True,exist_ok=False)
import importlib.util,types
spec=importlib.util.spec_from_file_location('server_runtime',source);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
probe_args=types.SimpleNamespace(iterations=20,warmup=20,accelerator='aicpu_ts',buffer_mib=1024,topology='ub-clos',run_id=None)
original=module.parallel('inspect',probe_args)
summary={'status':'RUNNING','campaign':str(folder),'baseline':{'native_time_us':16613.65,'native_bandwidth_GBps':32.31505,'accelerator':'aicpu_ts','buffer_mib':0},'trials':[],'original_system_topology':{row['host']:row['system_rootinfo_sha256'] for row in original}}
def save():(folder/'result.json').write_text(json.dumps(summary,indent=2))
def run_one(index,accelerator,buffer_mib):
 trial_dir=folder/('trial-'+str(index));trial_dir.mkdir(mode=0o700)
 command=['/bin/bash','/root/run_hccl_alltoall.sh','--iterations','20','--warmup','20','--timeout','600','--accelerator',accelerator,'--buffer-mib',str(buffer_mib),'--topology','ub-clos']
 row={'index':index,'command':command,'accelerator':accelerator,'buffer_mib':buffer_mib,'status':'RUNNING','topology':'ub-clos','started_unix':time.time()}
 summary['trials'].append(row);save();process=None;start_ticks=None
 try:
  with (trial_dir/'stdout').open('wb') as out,(trial_dir/'stderr').open('wb') as err:
   process=subprocess.Popen(command,stdout=out,stderr=err,stdin=subprocess.DEVNULL,start_new_session=True)
   start_ticks=Path('/proc',str(process.pid),'stat').read_text().rsplit(')',1)[1].split()[19];row.update(pid=process.pid,start_ticks=start_ticks);save()
   row['exit']=process.wait(timeout=900)
 except subprocess.TimeoutExpired:row['error_class']='ControllerWaitTimeout'
 finally:
  if process is not None and process.poll() is None:
   try:
    if Path('/proc',str(process.pid),'stat').read_text().rsplit(')',1)[1].split()[19]==start_ticks:os.kill(process.pid,signal.SIGTERM)
    process.wait(timeout=90)
   except (OSError,subprocess.TimeoutExpired):row['termination_unconfirmed']=True
  row['exit']=process.poll() if process is not None else None
  output=(trial_dir/'stdout').read_text(errors='replace')
  runs=re.findall(r'^Results: (/root/hccl_alltoall/results/hccl-[A-Za-z0-9-]+)$',output,re.M);row['native_runs']=runs
  if runs and (Path(runs[-1])/'result.json').is_file():
   native=json.loads((Path(runs[-1])/'result.json').read_text());row['native_result']=native
   good=row['exit']==0 and native.get('status')=='PASS' and native.get('data_size_bytes')==536870912 and native.get('warmup')==20 and native.get('iterations')==20 and native.get('accelerator')==accelerator and native.get('buffer_mib')==buffer_mib and native.get('topology')=='ub-clos' and native.get('check_result')=='success' and len(native.get('cleanup',[]))==2 and all(not r['remaining_task_processes'] for r in native.get('cleanup',[]))
   row['status']='PASS' if good else 'FAIL'
  else:row['status']='FAIL'
  row['finished_unix']=time.time();save()
 if row['status']!='PASS':
  row['error_tail']=[line[:450] for line in (trial_dir/'stderr').read_text(errors='replace').splitlines()[-6:]];save();return False
 return True

summary['status']='PASS' if run_one(1,'aicpu_ts',1024) else 'FAIL_NEEDS_SAVED_RECOVERY'
after=module.parallel('inspect',probe_args)
summary['system_topology_unchanged']=all(row['system_rootinfo_sha256']==summary['original_system_topology'][row['host']] for row in after)
assert summary['system_topology_unchanged'], 'Host-global topology must remain unchanged'
# Capture selected actual rank-0 routes and algorithm after execution.
summary['route_evidence']=[]
import collections
for trial in summary['trials']:
 if not trial.get('native_runs'):continue
 run=Path(trial['native_runs'][-1]);counts=collections.Counter();algorithms=[]
 for p in (run/'plog-rank-0').glob('**/plog-*.log'):
  if p.stat().st_size>20000000:continue
  for line in p.read_text(errors='replace').splitlines():
   if 'LinkData:' in line:
    protocol=re.search(r'protocol=([^,]+)',line);peer=re.search(r'remoteRankId=(\d+)',line)
    if protocol and peer:counts[('interhost' if int(peer.group(1))>=8 else 'intrahost')+':'+protocol.group(1)]+=1
   if 'algName[' in line and len(algorithms)<3:algorithms.append(line[-500:])
 summary['route_evidence'].append({'run':str(run),'link_counts':dict(counts),'algorithm_lines':algorithms})
save()
# Return bounded native results, never source or complete process logs.
for row in summary['trials']:
 if row.get('native_result'):
  keep=('status','run_id','data_size_bytes','aveg_time_us','aveg_time_ms','alg_bandwidth_GBps','check_result','iterations','warmup','accelerator','buffer_mib','topology','native_result_row','timing_mode','cleanup')
  row['native_result']={key:row['native_result'].get(key) for key in keep}
print(json.dumps(summary))

assert summary["status"]=="PASS", "HCCL failed; inspect saved effects before repeating"
