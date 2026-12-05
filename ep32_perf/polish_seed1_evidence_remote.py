"""Read existing profiler text/raw only. Never imports torch/ACL or exporters."""
import pathlib,json,csv,re,math,statistics,collections,hashlib,datetime
BASE=pathlib.Path('/root/deepep-build-validation')
NEW=BASE/'zero-polish-seeds123-host79-20261205-v1/round-1'
OLD=BASE/'zero-polish-bs32-64-128-host79-20261205-v1/group-BS128'
REPORT=BASE/'zero-polish-seeds123-host79-20261205-v1/evidence-seed1-readonly-v1'
assert not REPORT.exists(),'Evidence report exists; do not overwrite'
PAT=re.compile(r'\b(clock_wait_table|dispatch_server_dedup_kernel|dispatch_jit)\b')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def pct(a,q):
 a=sorted(a)
 if not a:return None
 x=(len(a)-1)*q;l=int(x);return a[l]+(a[min(l+1,len(a)-1)]-a[l])*(x-l)
def stats(a):
 return dict(n=len(a),mean=statistics.mean(a) if a else None,median=statistics.median(a) if a else None,p90=pct(a,.9),p99=pct(a,.99),max=max(a) if a else None)
def norm(row):return {k.replace(' ','').lower():v for k,v in row.items() if k}
def inspect_rank(output,rank):
 d=output/('case_00000/normal/clock_graph/dispatch/rank_%03d/replay_00'%rank)
 o=dict(rank=rank,path=str(d),exists=d.exists(),raw=[],csv_files=[],trace_files=[]);rows=[]
 for p in sorted(d.rglob('*')):
  if not p.is_file():continue
  rel=str(p.relative_to(d))
  if '/data/' in rel and any(x in p.name for x in ['ffts_profile','stars_soc']):o['raw'].append(dict(path=rel,bytes=p.stat().st_size,sha256=sha(p)))
  if p.name=='kernel_details.csv':
   selected=[]
   with p.open(newline='',encoding='utf-8-sig') as f:
    reader=csv.DictReader(f);o['csv_files'].append(dict(path=rel,bytes=p.stat().st_size,sha256=sha(p),columns=reader.fieldnames))
    for original in reader:
     r=norm(original);name=r.get('name',r.get('opname',''));m=PAT.search(name)
     if not m:continue
     start=r.get('starttime(us)');dur=r.get('duration(us)',r.get('taskduration(us)'))
     selected.append(dict(entry=m.group(0),name=name,logical='wait' if m.group(0)=='clock_wait_table' else 'dispatch',start=float(start) if start else None,duration=float(dur) if dur else None,source=rel,identity={k:v for k,v in r.items() if any(x in k for x in ['taskid','streamid','deviceid','modelid'])}))
   rows.extend(selected)
  if p.name=='trace_view.json' and p.stat().st_size<30000000:
   obj=json.loads(p.read_text());events=obj.get('traceEvents',[]) if isinstance(obj,dict) else obj
   matched=[]
   for e in events:
    m=PAT.search(str(e.get('name','')))
    if m and e.get('ph')=='X':matched.append(dict(entry=m.group(0),ts=e.get('ts'),dur=e.get('dur'),pid=e.get('pid'),tid=e.get('tid')))
   o['trace_files'].append(dict(path=rel,bytes=p.stat().st_size,sha256=sha(p),counts=dict(collections.Counter('wait' if x['entry']=='clock_wait_table' else 'dispatch' for x in matched)),records=matched))
 if rows and all(x['start'] is not None for x in rows):rows.sort(key=lambda x:x['start'])
 dispatch=[x for x in rows if x['logical']=='dispatch'];wait=[x for x in rows if x['logical']=='wait']
 vals=[x['duration'] for x in dispatch if x['duration'] is not None and math.isfinite(x['duration']) and x['duration']>0]
 fullkeys=[(r['name'],r['start'],r['duration'],tuple(sorted(r['identity'].items()))) for r in rows]
 ids=[tuple(sorted(r['identity'].items())) for r in rows if r['identity']]
 o.update(wait_count=len(wait),dispatch_count=len(dispatch),valid_duration_count=len(vals),alternate_wait_dispatch=[x['logical'] for x in rows]==['wait','dispatch']*100,exact_record_duplicates=len(fullkeys)-len(set(fullkeys)),task_stream_identity_present=len(ids),task_stream_identity_repeats=len(ids)-len(set(ids)),task_stream_repeat_note='Same task/stream IDs can be reused by graph nodes; repetition alone is not a duplicate duration record',dispatch_names=sorted(set(x['name'] for x in dispatch)),streams=sorted({str(v) for r in rows for k,v in r['identity'].items() if 'streamid' in k}),all100=stats(vals),first50=stats(vals[:50]),tail50=stats(vals[-50:]),records=rows)
 raw_data=[x for x in o['raw'] if not x['path'].endswith('.done')]
 o['ffts_files']=[x for x in raw_data if 'ffts_profile' in x['path']];o['stars_files']=[x for x in raw_data if 'stars_soc' in x['path']]
 return o
report=dict(scope='Existing profiler/raw/text read only; no exporter/reparse process, torch, ACL, NPU initialization or new measurement; no cross-device absolute time comparisons',observed_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),groups=[])
for label,root in [('seed1_BS32',NEW/'group-BS32'),('seed1_BS64',NEW/'group-BS64'),('seed1_BS128',NEW/'group-BS128'),('seed0_BS128',OLD)]:
 state=json.loads((root/'dispatch-state.json').read_text());run=state['runs'][0];output=pathlib.Path(run['output']);g=dict(label=label,state=state['status'],output=str(output),run={k:run.get(k) for k in ['correctness','exit','post_idle','statistics','clock_acceptance','native_revision','test_revision','wheel_sha256']},ranks=[inspect_rank(output,r) for r in range(16)])
 tails=[v['duration'] for r in g['ranks'] for v in r['records'] if v['logical']=='dispatch']
 selected=[v['duration'] for r in g['ranks'] for v in [x for x in r['records'] if x['logical']=='dispatch'][-50:]]
 g['pooled_tail50']=stats(selected);g['slowest_rank_tail_mean']=max((r['tail50']['mean'] for r in g['ranks'] if r['tail50']['mean'] is not None),default=None)
 recorded=run.get('statistics')
 g['saved_summary_matches_records']=None if not recorded or not selected else abs(g['pooled_tail50']['mean']-recorded['mean_us'])<1e-7 and abs(g['pooled_tail50']['p99']-recorded['p99_us'])<1e-7 and abs(g['slowest_rank_tail_mean']-recorded['slowest_rank_mean_us'])<1e-7
 g['profiler_error_excerpts']=[]
 for log in [root/('BS'+str(run['B']))/'process.stdout',root/('BS'+str(run['B']))/'process.stderr']:
  if log.exists():
   hits=[re.sub(r'[\x00-\x1f]',' ',x)[:300] for x in log.read_text(errors='replace').splitlines() if re.search(r'0 waits|Failed to get acl to npu flow|ValueError',x)]
   g['profiler_error_excerpts'].extend(list(dict.fromkeys(hits))[:3])
 report['groups'].append(g)
REPORT.mkdir();path=REPORT/'evidence.json';path.write_text(json.dumps(report,indent=2))
lines=['# Polish seed1 existing profiler evidence','',report['scope'],'','Detailed per-rank records, raw sizes/hashes and CSV columns: evidence.json','']
brief=[]
for g in report['groups']:
 ranks=g['ranks'];b=dict(label=g['label'],state=g['state'],ranks_with_ffts=sum(bool(r['ffts_files']) for r in ranks),ffts_bytes=[sum(x['bytes'] for x in r['ffts_files']) for r in ranks],stars_bytes=[sum(x['bytes'] for x in r['stars_files']) for r in ranks],wait_counts=[r['wait_count'] for r in ranks],dispatch_counts=[r['dispatch_count'] for r in ranks],trace_wait_counts=[sum(x['counts'].get('wait',0) for x in r['trace_files']) for r in ranks],trace_dispatch_counts=[sum(x['counts'].get('dispatch',0) for x in r['trace_files']) for r in ranks],all_alternate=all(r['alternate_wait_dispatch'] for r in ranks),exact_duplicates=sum(r['exact_record_duplicates'] for r in ranks),saved_summary_matches_records=g['saved_summary_matches_records'],pooled_tail50=g['pooled_tail50'])
 if g['label'] in ['seed1_BS32','seed1_BS64']:b['per_rank']=[{k:r[k] for k in ['rank','all100','first50','tail50','streams','task_stream_identity_present','task_stream_identity_repeats']} for r in ranks]
 brief.append(b);lines.extend(['## '+g['label'],'',json.dumps({k:v for k,v in b.items() if k!='per_rank'},indent=2),''])
(REPORT/'README.md').write_text('\n'.join(lines))
# Full per-rank evidence remains green local; return compact distribution bounds.
for g in brief:
 if 'per_rank' in g:
  ranks=g.pop('per_rank');g['per_rank_distribution_ranges']={segment:{metric:[min(r[segment][metric] for r in ranks),max(r[segment][metric] for r in ranks)] for metric in ['median','p90','max','mean']} for segment in ['all100','first50','tail50']};g['identity_fields_present_all']=all(r['task_stream_identity_present']==200 for r in ranks);g['identity_repeat_counts']=[r['task_stream_identity_repeats'] for r in ranks];g['streams_by_rank']=[r['streams'] for r in ranks]
print(json.dumps(dict(status='READ_ONLY_EVIDENCE_COMPLETE',report=str(path),readme=str(REPORT/'README.md'),report_sha256=sha(path),groups=brief),separators=(',',':')))
