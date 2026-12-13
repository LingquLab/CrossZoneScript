"""Bastion coordinator: all preparation is complete before waiting or taking locks."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,math,pathlib,select,shlex,statistics,subprocess,sys,time
ROOT=pathlib.Path(__file__).parent
HOSTS=['7.248.102.'+str(n) for n in range(57,65)]
RESOURCE_WAIT_SECONDS=600
RESOURCE_POLL_SECONDS=10

def ssh(host,source,timeout=30):
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','root@'+host,'python3 -'],input=source,capture_output=True,text=True,timeout=timeout)
 assert p.returncode==0,p.stderr[-700:];return json.loads(p.stdout)

def occupancy():
 try:
  p=subprocess.run(['/home/hzy/check-podc-status.sh'],capture_output=True,text=True,timeout=35)
  assert p.returncode in (0,1,3),p.stderr[-900:]
  r=json.loads(p.stdout);assert r['summary']['devices']==64
 except Exception as exc:
  return dict(safe_to_use=False,summary=dict(environments=8,devices=64,idle=0,busy=0,unknown=64),environments=[],resource_check_error=type(exc).__name__+': '+str(exc)[-1200:])
 partial=[e for e in r['environments'] if 0<sum(d['state']=='busy' for d in e['devices'])<8]
 def inspect(e):
  host=e['endpoint'].split('@')[-1].split(':')[0]
  source='import subprocess,sys\np=subprocess.run(["python3",'+repr(str(ROOT/'occupancy.py'))+'],capture_output=True,text=True,timeout=20)\nsys.stdout.write(p.stdout)\nsys.stderr.write(p.stderr)\nraise SystemExit(p.returncode)\n'
  try:return dict(host=host,status='observed',evidence=ssh(host,source))
  except Exception as exc:return dict(host=host,status='unknown',observed_at_utc=datetime.now(timezone.utc).isoformat(),error_type=type(exc).__name__,error=str(exc)[-1600:])
 if partial:
  with ThreadPoolExecutor(max_workers=8) as pool:r['partial_ownership']=list(pool.map(inspect,partial))
  if any(row['status']=='unknown' for row in r['partial_ownership']):r['safe_to_use']=False
  folder=ROOT/'ownership';folder.mkdir(parents=True,exist_ok=True)
  path=folder/('partial-probe-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json');path.write_text(json.dumps(r['partial_ownership'],indent=2));r['partial_ownership_record']=str(path)
 return r

def acquire(argv):
 started=time.monotonic();polls=[]
 while True:
  snap=occupancy();polls.append(dict(observed_at_utc=datetime.now(timezone.utc).isoformat(),summary=snap['summary'],partial_ownership=snap.get('partial_ownership',[])))
  (ROOT/'resource-polls.json').write_text(json.dumps(polls,indent=2))
  if snap['safe_to_use']:
   clients=[]
   for node,host in enumerate(HOSTS):
    # port is passed last to lease.py.
    remote=shlex.join(['python3',str(ROOT/'lease.py'),*argv[:-1],str(node),argv[-1]])
    clients.append(subprocess.Popen(['ssh','-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','root@'+host,remote],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True))
   def ready(p):return p.stdout.readline().strip() if select.select([p.stdout],[],[],30)[0] else 'LEASE_TIMEOUT'
   with ThreadPoolExecutor(max_workers=8) as pool:markers=list(pool.map(ready,clients))
   (ROOT/'last-lease-markers.json').write_text(json.dumps(dict(markers=markers)))
   if markers==['LEASE_READY']*8:
    for p in clients:p.stdin.write('RUN\n');p.stdin.flush()
    return clients,polls
   for p,m in zip(clients,markers):
    if m=='LEASE_READY':
     try:p.stdin.write('ABORT\n');p.stdin.flush()
     except BrokenPipeError:pass
   for p in clients:
    try:p.communicate(timeout=45)
    except subprocess.TimeoutExpired:p.terminate();p.communicate(timeout=10)
  if time.monotonic()-started>=RESOURCE_WAIT_SECONDS:raise RuntimeError(f'Did not acquire all eight idle hosts within {RESOURCE_WAIT_SECONDS} seconds')
  time.sleep(min(RESOURCE_POLL_SECONDS,max(0,RESOURCE_WAIT_SECONDS-(time.monotonic()-started))))

def collect(host,node,run_id):
 probe='''import json,pathlib
root=pathlib.Path(ROOT_VALUE);folder=root/'results'/RUN_VALUE
rows=[]
for rank in range(NODE_VALUE*8,(NODE_VALUE+1)*8):
 p=folder/f'rank{rank:04d}.json'
 if p.is_file():rows.append(json.loads(p.read_text()))
p=folder/('node'+str(NODE_VALUE)+'-worker.log')
errors=[]
if p.is_file():
 for line in p.read_text(errors='replace').splitlines():
  if any(k in line for k in ['Error:','error:','AssertionError','compilation disabled']):
   errors.append(line[-1000:])
   if len(errors)>=5:break
abort=folder/'abort-request.json'
print(json.dumps(dict(rows=rows,errors=errors,log=str(p),abort_request=json.loads(abort.read_text()) if abort.is_file() else None)))
'''.replace('ROOT_VALUE',repr(str(ROOT))).replace('RUN_VALUE',repr(run_id)).replace('NODE_VALUE',str(node))
 wrapper='import subprocess,sys\np=subprocess.run(["docker","exec","-i","deepep_test","python3","-"],input='+repr(probe)+',capture_output=True,text=True,timeout=30)\nsys.stdout.write(p.stdout)\nraise SystemExit(p.returncode)\n'
 return ssh(host,wrapper,45)

def stats(values):
 ordered=sorted(values);position=.95*(len(values)-1);i=int(position);p95=ordered[i]+(ordered[min(i+1,len(values)-1)]-ordered[i])*(position-i)
 return dict(mean_us=statistics.mean(values),median_us=statistics.median(values),p95_us=p95,min_us=min(values),max_us=max(values))

def summarize(rows,branch,bs,mode):
 assert len(rows)==64 and {r['rank'] for r in rows}==set(range(64)) and all(r['pass_'] for r in rows)
 rows=sorted(rows,key=lambda r:r['rank']);refs=[s['reference_cycle'] for s in rows[0]['clock_samples']]
 assert len(refs)==50 and all([s['reference_cycle'] for s in r['clock_samples']]==refs for r in rows)
 assert all(len(r['durations_us'])==50 and r['verified_aligned_launches']==106 for r in rows)
 signatures=[[(e['operation'],e['error']) for e in row['alignment_rejections']] for row in rows]
 assert all(sig==signatures[0] for sig in signatures), 'Ranks disagree on rejected alignment attempts'
 rounds=[max(r['durations_us'][i] for r in rows) for i in range(50)]
 assert all(not row['source_modified'] and row['source_patch'] is None and row['commit']=='409f609c672d16b368ea97001daa91b7e8c94012' for row in rows)
 r=dict(rejected_alignment_count=rows[0]['rejected_alignment_count'],alignment_rejections=rows[0]['alignment_rejections'],total_fused_launches=rows[0]['total_fused_launches'],calibration_retry_count=rows[0]['calibration_retry_count'],source_modified=False,source_patch=rows[0]['source_patch'],branch=branch,commit=rows[0]['commit'],bs=bs,mode=mode,validated_rank_count=64,correctness=dict(rounds=3,finite_output='PASS',repeated_output='PASS',mte_reference='PASS',expert_counts='PASS'),metrics=stats(rounds),round_max_us=rounds,aggregate_tokens_per_second=64*bs/(statistics.mean(rounds)/1e6),clock_alignment=dict(status='PASS',measured_rounds=50,aligned_launches_per_rank=106,lead_us=200000,wait_in_event=False,max_release_skew_us=max(row['max_measured_release_skew_us'] for row in rows),max_calibration_error_bound_us=max(row['max_calibration_error_bound_us'] for row in rows)))
 if mode=='profile':
  critical=max(rows,key=lambda row:row['durations_us'][-1]);families=sorted({f['family'] for row in rows for f in row['profile']['families']})
  family_summary=[]
  for family in families:
   entries=[f for row in rows for f in row['profile']['families'] if f['family']==family]
   family_summary.append(dict(family=family,events=sum(f['events'] for f in entries),median_rank_union_us=statistics.median(f['rank_union_us'] for f in entries),max_rank_union_us=max(f['rank_union_us'] for f in entries)))
  fixed={}
  for family in ['AIV_METADATA','AIC_METADATA_WAIT','AIC_END_SYNC','AIV_FINAL_CROSS_RANK_WAIT','AIV_OUTPUT_SYNC','AIV_FINAL_REDUCE_POLL']:
   values=[]
   for i in range(50):
    row=max(rows,key=lambda row:row['durations_us'][i]);entry=row['fixed_timer_rounds'][i].get(family)
    if entry:values.append(entry['max_lane_us'])
   if values:fixed[family]=dict(mean_on_event_slowest_rank_max_lane_us=statistics.mean(values),measured_rounds=len(values))
  r.update(trace_rank_count=64,trace_iteration=50,total_native_events=sum(row['trace_events'] for row in rows),reference_measured_call=dict(rank=critical['rank'],host=HOSTS[critical['rank']//8],profile=critical['profile']),family_summary=family_summary,fixed_timer_50_rounds=fixed,trace_zip_total_bytes=sum(row['trace_zip_bytes'] for row in rows),semantics='Per-family windows overlap across lanes and families. Final-round traces are separate from 50-round fixed-timer statistics.')
 return r

def main():
 deployment=json.loads((ROOT/'deployment-state.json').read_text());assert deployment['pass_'] and deployment['commits']=={'m128':'409f609c672d16b368ea97001daa91b7e8c94012'}
 previous=ROOT/'benchmark-state.json'
 if previous.is_file():
  old=json.loads(previous.read_text());assert old['stage']!='benchmark_running'
  history=ROOT/'state-history';history.mkdir(exist_ok=True);(history/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-benchmark-state.json')).write_bytes(previous.read_bytes())
 state=dict(stage='benchmark_starting',pass_=False,resource_wait_timeout_seconds=RESOURCE_WAIT_SECONDS,resource_poll_interval_seconds=RESOURCE_POLL_SECONDS,commits=deployment['commits'],world=64,hosts=HOSTS,batch_sizes=[256,1024],topk=6,num_experts=384,hidden=5120,intermediate_hidden=2304,shared_experts=1,routing='balanced',dispatch_urma=False,combine_urma=True,combine_version='v0',clock_alignment=True,warmups=50,iterations=50,runtime_jit_compilation=False,source_modified=False,cases=[])
 def save():state['observed_at_utc']=datetime.now(timezone.utc).isoformat();(ROOT/'benchmark-state.json').write_text(json.dumps(state,indent=2))
 save()
 try:
  index=0
  for bs in [256,1024]:
   for branch in ['m128']:
    for mode in ['baseline']:
     index+=1;run_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+branch+'-bs'+str(bs)+'-'+mode
     state.update(stage='waiting_resources',active_run=run_id);save()
     clients,polls=acquire([branch,str(bs),mode,run_id,str(34910+index)])
     state.update(stage='benchmark_running',test_started=True);save()
     def wait(p):
      stdout,stderr=p.communicate(timeout=675);return dict(exit_code=p.returncode,markers=stdout.splitlines()[-2:],diagnostics=stderr.splitlines()[-2:])
     with ThreadPoolExecutor(max_workers=8) as pool:exits=list(pool.map(wait,clients))
     with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(lambda item:collect(item[1],item[0],run_id),enumerate(HOSTS)))
     (ROOT/(run_id+'-records.json')).write_text(json.dumps(nodes))
     assert all(p['exit_code']==0 for p in exits),'Worker failure; saved node logs for '+run_id+('; unknown occupancy/mapping'  if any(n.get('abort_request') for n in nodes) else '')
     rows=[row for node in nodes for row in node['rows']];result=summarize(rows,branch,bs,mode);result.update(run_id=run_id,resource_poll_count=len(polls),node_logs=[n['log'] for n in nodes])
     state['cases'].append(result);save()
  state.update(stage='benchmark_complete',pass_=True)
 except Exception as exc:state.update(stage='benchmark_failed_or_incomplete',error_type=type(exc).__name__,error=str(exc)[-1600:])
 try:
  final=occupancy();state['postflight']=dict(summary=final['summary'],partial_ownership=final.get('partial_ownership',[]),resources_reserved=False)
 except Exception as exc:state['postflight']=dict(error_type=type(exc).__name__,error=str(exc)[-500:])
 save();export=json.loads(json.dumps(state))
 for case in export.get('cases',[]):case.pop('round_max_us',None)
 print(json.dumps(export));return 0 if state['pass_'] else 1

if __name__=='__main__':raise SystemExit(main())
