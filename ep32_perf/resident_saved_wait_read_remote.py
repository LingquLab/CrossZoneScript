import pathlib,json,hashlib,statistics,datetime,re,itertools
R=pathlib.Path('/root/deepep-build-validation/smooth-resident-8c1e35f-noprof-host79-20261206-v1/expert/group-BS32')
s=json.loads((R/'dispatch-state.json').read_text());run=s['runs'][0];out=pathlib.Path(run['output']);assert out.is_relative_to(R)
def quant(v,p):
 if not v:return None
 a=sorted(v);i=(len(a)-1)*p;lo=int(i);hi=min(lo+1,len(a)-1);return a[lo]+(a[hi]-a[lo])*(i-lo)
def dist(v):return dict(min=min(v),median=statistics.median(v),p99=quant(v,.99),max=max(v)) if v else 'missing'
def rle(v):
 a=[];start=0
 for n,g in itertools.groupby(v):
  count=len(list(g));a.append([start,start+count-1,n]);start+=count
 return a
result=dict(read_only=True,no_NPU_no_replay_no_recalibration_no_profiler_parse=True,UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),root=str(R),native_pin=run['native_revision'],test_pin=run['test_revision'],wheel_sha256=run['wheel_sha256'],units='device cycles; no subtraction across ranks',late_definition='enter >= own deadline; RLE=[first_iter,last_iter,late_core_count]',ranks=[])
for rank in range(16):
 p=out/('case_00000/normal/clock_graph/dispatch/rank_%03d/replay_00_failure.json'%rank)
 row=dict(rank=rank,path=str(p))
 if not p.exists():row['status']='missing';result['ranks'].append(row);continue
 v=json.loads(p.read_text());table=v.get('table',[]);records=v.get('records',[]);cores=v.get('cores');stride=v.get('stride_words');bad=[];late=[];early=0;gaps=[];samples={}
 complete=len(table)==len(records)==100 and cores==56
 for i,node in enumerate(records):
  if len(node)!=cores:complete=False
  late.append(0)
  for c,x in enumerate(node):
   if len(x)!=stride or len(x)<4 or x[0]<=0 or x[1]<x[0]:complete=False
   if len(x)<4:continue
   if x[2]!=1 or x[3]!=c:bad.append([i,c,x[2],x[3]])
   if i<len(table):late[-1]+=int(x[0]>=table[i]);early+=int(x[1]<table[i])
   if i+1<len(records) and c<len(records[i+1]) and len(records[i+1][c])>=2:gaps.append(records[i+1][c][0]-x[1])
  if rank==0 and i in [0,1,2,50,99] and i<len(table):
   samples[str(i)]={'enter_minus_deadline':{'min':min(x[0]-table[i] for x in node),'max':max(x[0]-table[i] for x in node)},'release_minus_deadline':{'min':min(x[1]-table[i] for x in node),'max':max(x[1]-table[i] for x in node)}}
 steps=[b-a for a,b in zip(table,table[1:])]
 row.update(status='saved',sha256=hashlib.sha256(p.read_bytes()).hexdigest(),iterations=len(records),cores=cores,records_complete=complete,owner_tag_ok=not bad,owner_tag_bad_count=len(bad),late_cores_total=sum(late),early_releases=early,first_late_iter=next((i for i,n in enumerate(late) if n),None),late_counts_rle=rle(late),table_step=dist(steps),same_core_next_enter_minus_release=dist(gaps))
 if rank==0:row['samples']=samples
 result['ranks'].append(row)
obs=out/'clock-observation';modelpaths=sorted(obs.glob('rank_000/validation_*.models.json'));result['saved_model_summaries']=[]
for p in modelpaths:
 v=json.loads(p.read_text());result['saved_model_summaries'].append({'file':str(p),'phase':v.get('phase'),'replay_id':v.get('replay_id'),'models':[{k:m.get(k,'missing') for k in ['rank','rate_ppm','residual_cycles','holdout_limit_cycles','residual_validated','rate_resolved','rate_clamped','fit_windows','holdout_window']} for m in v.get('models',[])]})
result['clock_metadata_files']=[str(p) for p in (out/'case_00000/normal/clock_graph/dispatch').glob('rank_*/clock_alignment.json')]
text=(R/'BS32/process.stdout').read_text(errors='replace');events=[]
for line in text.splitlines():
 if '[LL ST] ' not in line:continue
 try:events.append(json.loads(line.split('[LL ST] ',1)[1]))
 except (ValueError,TypeError):pass
result['saved_phase_evidence']={'by_rank':[{'rank':r,'events':[{k:e[k] for k in ['phase','failed_phase','correctness','repeat','seed','iteration'] if k in e} for e in events if e.get('rank')==r]} for r in range(16)],'pregraph_check_completed_count':'missing unless explicit completion appears in saved events; no inference from absent captures'}
result['missing_replay_files']=sum(x.get('status')=='missing' for x in result['ranks'])
print(json.dumps(result,separators=(',',':')))
