import pathlib,json,hashlib,statistics,datetime,itertools,subprocess,os
BASE=pathlib.Path('/root/deepep-build-validation/smooth-expert-major-eac9827-noprof-host79-20261206-v1/expert')
def quant(v,p):
 a=sorted(v);i=(len(a)-1)*p;lo=int(i);return a[lo]+(a[min(lo+1,len(a)-1)]-a[lo])*(i-lo)
def dist(v):return dict(min=min(v),median=statistics.median(v),p99=quant(v,.99),max=max(v)) if v else 'missing'
def rle(v):
 out=[];i=0
 for n,g in itertools.groupby(v):
  count=len(list(g));out.append([i,i+count-1,n]);i+=count
 return out
result=dict(read_only=True,no_NPU_no_replay_no_recalibration_no_profiler_parse=True,UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),units='cycles; each rank own device domain only',gap_definition='same-core enter[i+1]-release[i], includes Dispatch+graph scheduling; not pure kernel time',late_definition='enter>=deadline; RLE[first_iter,last_iter,count]',groups=[])
for batch in [64,32]:
 root=BASE/('group-BS'+str(batch));state=root/'dispatch-state.json';g=dict(batch=batch,root=str(root),ranks=[])
 if not state.exists():g['status']='missing state';result['groups'].append(g);continue
 run=json.loads(state.read_text())['runs'][0];out=pathlib.Path(run['output']);assert out.is_relative_to(root)
 g.update(native_pin=run['native_revision'],test_pin=run['test_revision'],wheel_sha256=run['wheel_sha256'],output=str(out))
 for rank in range(16):
  p=out/('case_00000/normal/clock_graph/dispatch/rank_%03d/'%rank)/('replay_00_failure.json' if batch==64 else 'replay_00.json');row=dict(rank=rank)
  if not p.exists():row['status']='missing';g['ranks'].append(row);continue
  v=json.loads(p.read_text());records=v.get('records',[]);table=v.get('table',v.get('summary',{}).get('deadline_table',[]));cores=v.get('cores',len(records[0]) if records else 0);stride=v.get('stride_words',len(records[0][0]) if records and records[0] else 0)
  if not table:row['status']='missing deadline table';g['ranks'].append(row);continue
  complete=len(table)==len(records)==100 and cores==56;bad=0;late=[];early=0;gaps=[];samples={}
  for i,node in enumerate(records):
   complete=complete and len(node)==cores;late.append(0)
   for c,x in enumerate(node):
    if len(x)!=stride or len(x)<4 or x[0]<=0 or x[1]<x[0]:complete=False
    if len(x)<4:continue
    bad+=int(x[2]!=1 or x[3]!=c)
    if i<len(table):late[-1]+=int(x[0]>=table[i]);early+=int(x[1]<table[i])
    if i+1<len(records) and c<len(records[i+1]) and len(records[i+1][c])>=2:gaps.append(records[i+1][c][0]-x[1])
   if i in [0,1,2,50,99] and i<len(table):samples[str(i)]={'enter_minus_deadline':[min(x[0]-table[i] for x in node),max(x[0]-table[i] for x in node)],'release_minus_deadline':[min(x[1]-table[i] for x in node),max(x[1]-table[i] for x in node)]}
  row.update(status='saved',records_complete=complete,owner_tag_ok=bad==0,owner_tag_bad=bad,iterations=len(records),cores=cores,late_total=sum(late),early_releases=early,first_late_iter=next((i for i,n in enumerate(late) if n),None),late_counts_rle=rle(late),table_step=dist([b-a for a,b in zip(table,table[1:])]),same_core_gap=dist(gaps),samples=samples,path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest())
  g['ranks'].append(row)
 g['models']=[]
 for p in sorted((out/'clock-observation/rank_000').glob('validation_*.models.json')):
  v=json.loads(p.read_text());ms=v.get('models',[]);g['models'].append({'phase':v.get('phase'),'replay_id':v.get('replay_id'),'per_rank':[{k:m.get(k,'missing') for k in ['rank','residual_validated','rate_resolved','rate_clamped']} for m in ms]})
 g['missing_count']=sum(x.get('status')!='saved' for x in g['ranks']);result['groups'].append(g)
# A single non-waiting process occupancy query; no new device launch.
root=BASE/'group-BS64';p=subprocess.run(['/usr/bin/python3',str(root/'check_npu_status.py'),str(root/'env_list.json'),'--wait-timeout','0'],capture_output=True,text=True,timeout=20)
result['fresh_occupancy']={'UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'exit':p.returncode}
try:
 v=json.loads(p.stdout);result['fresh_occupancy'].update({k:v.get(k) for k in ['checked_at','status','safe_to_use','summary','environments']})
except ValueError:result['fresh_occupancy']['error']='missing machine-readable status'
owned=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
 try:
  a=(proc/'cmdline').read_bytes().split(b'\0');cmd=b' '.join(a).decode(errors='replace');exe=pathlib.Path(a[0].decode(errors='replace')).name if a else ''
  if str(BASE) in cmd and (exe in ['bisheng','ccec','ninja','cmake','make'] or 'test_ep_low_latency.py' in cmd or 'smooth_oraclefix_noprof_entry.py' in cmd):owned.append(int(proc.name))
 except OSError:pass
result['owned_pids']=owned
print(json.dumps(result,separators=(',',':')))
