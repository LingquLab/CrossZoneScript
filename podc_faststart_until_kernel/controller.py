"""Bastion coordinator: all preparation is complete before waiting or taking locks."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,math,pathlib,select,shlex,statistics,subprocess,sys,time
ROOT=pathlib.Path(__file__).parent
HOSTS=['7.248.102.'+str(n) for n in range(57,65)]
RESOURCE_WAIT_SECONDS=600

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
  if time.monotonic()-started>=RESOURCE_WAIT_SECONDS:raise RuntimeError('Did not acquire all eight idle hosts within 600 seconds')
  time.sleep(min(10,max(0,RESOURCE_WAIT_SECONDS-(time.monotonic()-started))))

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
kernel_indicators=[]
log_paths=[p]+list((folder/'device-logs'/('node'+str(NODE_VALUE))).rglob('*'))[:64]
remaining=12*1024*1024
for log_path in log_paths:
 if not log_path.is_file() or log_path.is_symlink() or remaining<=0:continue
 with log_path.open('rb') as stream:chunk=stream.read(min(remaining,2*1024*1024))
 remaining-=len(chunk)
 for line in chunk.decode(errors='replace').splitlines():
  if any(marker in line.lower() for marker in ['aicore exception','aivector exception','vector core exception','kernel task failed','device task exception','memory out of bounds','507035','507015','507014']):
   kernel_indicators.append(str(log_path.name)+': '+line[-900:])
   if len(kernel_indicators)>=16:break
 if len(kernel_indicators)>=16:break
abort=folder/'abort-request.json'
print(json.dumps(dict(rows=rows,errors=errors,kernel_indicators=kernel_indicators,log=str(p),abort_request=json.loads(abort.read_text()) if abort.is_file() else None)))
'''.replace('ROOT_VALUE',repr(str(ROOT))).replace('RUN_VALUE',repr(run_id)).replace('NODE_VALUE',str(node))
 wrapper='import subprocess,sys\np=subprocess.run(["docker","exec","-i","deepep_test","python3","-"],input='+repr(probe)+',capture_output=True,text=True,timeout=30)\nsys.stdout.write(p.stdout)\nraise SystemExit(p.returncode)\n'
 return ssh(host,wrapper,45)

def stats(values):
 ordered=sorted(values);position=.95*(len(values)-1);i=int(position);p95=ordered[i]+(ordered[min(i+1,len(values)-1)]-ordered[i])*(position-i)
 return dict(mean_us=statistics.mean(values),median_us=statistics.median(values),p95_us=p95,min_us=min(values),max_us=max(values))

def summarize(rows,branch,bs,mode):
 assert len(rows)==64 and {r['rank'] for r in rows}==set(range(64)) and all(r['pass_'] for r in rows)
 assert all(r['stage']=='complete' and r['world']==64 and r['branch']==branch and r['bs']==bs and r['mode']==mode and r['output_verified_after_measurement'] and r['faststart_kernel_completed'] and all(math.isfinite(v) and v>0 for v in r['durations_us']) for r in rows)
 assert all(r['correctness']==dict(rounds=3,finite_output='PASS',repeated_output='PASS',mte_reference='PASS',expert_counts='PASS') for r in rows)
 rows=sorted(rows,key=lambda r:r['rank']);refs=[s['reference_cycle'] for s in rows[0]['clock_samples']]
 assert len(refs)==50 and all([s['reference_cycle'] for s in r['clock_samples']]==refs for r in rows)
 assert all(len(r['durations_us'])==50 and r['verified_aligned_launches']==106 for r in rows)
 signatures=[[(e['operation'],e['error']) for e in row['alignment_rejections']] for row in rows]
 assert all(sig==signatures[0] for sig in signatures), 'Ranks disagree on rejected alignment attempts'
 rounds=[max(r['durations_us'][i] for r in rows) for i in range(50)]
 assert all(not row['source_modified'] and row['source_patch'] is None and row['commit']=='6ed077d7fc75c46ca328fd1b08f9997caa4ca719' for row in rows)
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
