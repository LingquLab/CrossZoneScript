import json
from pathlib import Path
from auth import run_jump

node_code=(Path(__file__).parent/'node_run.py').read_text()
compile(node_code,'dispatch-full-node-run','exec')
remote=r'''import concurrent.futures,json,math,shlex,statistics,subprocess,time
code=NODE_CODE
run_id='dispatch-full-9deb-babd8e0-abba-v1'
audit='/dev/shm/dispatch-full-control-9deb6eb9'
from pathlib import Path
Path(audit).mkdir(exist_ok=True)
record=Path(audit)/(run_id+'.json')
if record.exists():
 saved=json.loads(record.read_text())
 assert saved.get('status')=='WAITING_IDLE_WINDOW_ENDED' and saved.get('npu_started') is False,'Existing run has hardware effects; inspect evidence before any replay'
def gate(suffix):
 script="import concurrent.futures,json,subprocess;\n"+"def p(i):\n r=subprocess.run(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=8);return r.returncode==0 and 'No process in device.' in r.stdout and 'Process id:' not in r.stdout\n"+"with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:r=list(pool.map(p,range(8)))\nprint(json.dumps(r))"
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),'python3 -c '+shlex.quote(script)],capture_output=True,text=True,timeout=15)
 return p.returncode==0 and json.loads(p.stdout)==[True]*8
start=time.monotonic();idle_since=None;stable=False
while time.monotonic()-start<900:
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:states=list(pool.map(gate,[61,62]))
 if all(states):
  if idle_since is None:idle_since=time.monotonic()
  if time.monotonic()-idle_since>=60:stable=True;break
 else:idle_since=None
 time.sleep(5)
if not stable:
 result=dict(status='WAITING_IDLE_WINDOW_ENDED',npu_started=False,hosts=[61,62])
 record.write_text(json.dumps(result));print(json.dumps(result));raise SystemExit(0)
def node(index):
 suffix=61+index
 command='DISPATCH_NODE_INDEX='+str(index)+' timeout -k 20 550 python3 -u -c '+shlex.quote(code)
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),command],capture_output=True,text=True,timeout=580)
  if p.returncode:return dict(node=index,status='SUPERVISOR_FAILED',exit=p.returncode,error=p.stderr[-1500:])
  return json.loads(p.stdout.splitlines()[-1])
 except subprocess.TimeoutExpired:return dict(node=index,status='SUPERVISOR_TIMED_OUT')
def cancel():
 def one(suffix):
  path='/dev/shm/dispatch-full-host-9deb6eb9/'+run_id+'/cancel'
  subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),'touch '+shlex.quote(path)],capture_output=True,timeout=12)
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(one,[61,62]))
nodes=[]
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 futures=[pool.submit(node,i) for i in (0,1)]
 for future in concurrent.futures.as_completed(futures):
  row=future.result();nodes.append(row)
  if row['status']!='PASS':cancel()
record.write_text(json.dumps(dict(nodes=nodes),indent=2))
summary=dict(status='FAIL',run_id=run_id,candidate='babd8e082f2ae4319577ec4cebdf7f9f3de20485',npu_started=any(n.get('npu_started',False) for n in nodes),nodes=[{k:v for k,v in n.items() if k!='windows'} for n in nodes],metrics=[])
if all(n['status']=='PASS' and n['owned_remaining']==0 for n in nodes):
 windows={}
 for n in nodes:
  for window in n['windows']:windows.setdefault(window['index'],[]).extend(window['rows'])
 baseline={}
 for index,rows in sorted(windows.items()):
  assert len(rows)==48,'Expected 16 ranks times 3 cases'
  for row in rows:
   assert row['op_mode']=='full' and row['mte_combine_reference']=='PASS' and row['finite_output']=='PASS' and row['repeated_output']=='PASS' and row['expert_counts']=='PASS' and row['cleanup_completed']
   key=(row['rank'],row['tokens_per_rank'])
   if key not in baseline:baseline[key]=row['output_sha256']
   assert baseline[key]==row['output_sha256'],'New/old final output differs'
 for tokens in (32,128,1024):
  for order,indices in [(0,(1,4)),(1,(2,3))]:
   values=[]
   for index in indices:
    rows=[r for r in windows[index] if r['tokens_per_rank']==tokens]
    assert sorted(r['rank'] for r in rows)==list(range(16))
    assert all(len(r['measurement']['samples'])==30 for r in rows)
    values += [max(r['measurement']['samples'][i]['duration_us'] for r in rows) for i in range(30)]
   ordered=sorted(values)
   def percentile(q):
    x=q*(len(ordered)-1);a=math.floor(x);b=math.ceil(x);return ordered[a]+(ordered[b]-ordered[a])*(x-a)
   summary['metrics'].append(dict(tokens_per_rank=tokens,source_contiguous=order,count=len(values),p50_us=percentile(.5),p95_us=percentile(.95),minimum_us=min(values),maximum_us=max(values)))
 summary.update(status='PASS',cross_mode_exact_output=True,rank_case_checks=192)
(Path(audit)/(run_id+'-summary.json')).write_text(json.dumps(summary,indent=2))
print(json.dumps(summary))
'''.replace('NODE_CODE',repr(node_code))
compile(remote,'dispatch-full-controller','exec')
result=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=1530))
Path('dispatch-full-abba-result.json').write_text(json.dumps(result,indent=2))
assert result['status']=='PASS',json.dumps(result,ensure_ascii=True)[:2900]
print(json.dumps(result,ensure_ascii=True))
