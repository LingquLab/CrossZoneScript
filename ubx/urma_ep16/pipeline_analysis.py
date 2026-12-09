"""Compare verified saved traces before/after eight-token pipelining; no NPU work."""
import argparse,collections,hashlib,json,statistics
from pathlib import Path
CASES=(('a0fc15e','e38080ca4a39b49deadc95da3ce59a1697954ee74fae93c09288c31d297f6af5'),
       ('ed6c166','45b7ccc527f9ce192939dc8cec387411b65435d7647d7985eca250d8c9cf89a2'))

def stats(values):
 values=sorted(values)
 return dict(count=len(values),min_us=round(values[0],3),mean_us=round(statistics.mean(values),3),
             p95_us=round(values[min(len(values)-1,int(.95*len(values)))],3),max_us=round(values[-1],3)) if values else None

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file');parser.parse_args()
 cases=[];saved=[];totals=[]
 for revision,digest in CASES:
  path=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')/revision/'bs512-urma-nda32p5-attempt2.last.trace.json'
  data=path.read_bytes();assert hashlib.sha256(data).hexdigest()==digest
  grouped=collections.defaultdict(list)
  for e in json.loads(data)['traceEvents']:
   if e.get('ph')=='X' and isinstance(e.get('pid'),int) and isinstance(e.get('tid'),int) and 0<=e['pid']<16 and 0<=e['tid']<24:
    grouped[e['pid'],e['tid']].append(e)
  assert len(grouped)==384
  rows=[]
  for (rank,core),events in sorted(grouped.items()):
   dispatch=[e for e in events if e['name']=='Dispatch'];assert len(dispatch)==1
   origin=dispatch[0]['ts']
   def spans(name):return sorted([e for e in events if e['name']==name],key=lambda e:e['ts'])
   submit=[e for e in spans('submit_window') if e.get('args',{}).get('token',0)>0]
   doorbells=spans('urma_doorbell');loads=spans('urma_source_load_issue')
   assert all(1<=e['args']['token']<=64 for e in submit)
   count=sum(e['args']['token'] for e in submit)
   if revision=='ed6c166':
    assert sum(e['args']['token'] for e in doorbells)==count and len(doorbells)==len(submit)
    assert bool(submit)==(core%6<5)
   def end(e):return e['ts']+e['dur']-origin
   row=dict(rank=rank,core=core,role='CLOS' if core%6<2 else 'Fullmesh' if core%6<5 else 'producer',
       wqes=count,batches=len(submit),submit_active_us=round(sum(e['dur'] for e in submit),3),
       first_sq_window_end_us=round(end(submit[0]),3) if submit else None,
       last_sq_window_end_us=round(end(submit[-1]),3) if submit else None,
       first_doorbell_end_us=round(end(doorbells[0]),3) if doorbells else None,
       last_doorbell_end_us=round(end(doorbells[-1]),3) if doorbells else None,
       source_batches=len(loads),last_source_load_end_us=round(end(loads[-1]),3) if loads else None,
       first_three_wqe_batches=[e['args']['token'] for e in submit[:3]])
   if doorbells and loads:row['doorbell_before_last_source_load']=end(doorbells[0])<end(loads[-1])
   rows.append(row)
  totals.append({(r['rank'],r['core']):r['wqes'] for r in rows})
  aggregate={}
  for role in ('CLOS','Fullmesh','all'):
   selected=[r for r in rows if r['wqes'] and (role=='all' or r['role']==role)]
   aggregate[role]={field:stats([r[field] for r in selected if r[field] is not None]) for field in
       ('first_sq_window_end_us','last_sq_window_end_us','first_doorbell_end_us','last_doorbell_end_us')}
   aggregate[role].update(total_wqes=sum(r['wqes'] for r in selected),total_batches=sum(r['batches'] for r in selected),
      mean_submit_active_us=round(statistics.mean(r['submit_active_us'] for r in selected),3),
      early_doorbell_owners=sum(r.get('doorbell_before_last_source_load',False) for r in selected))
  cases.append(dict(revision=revision,trace_sha_verified=True,aggregates=aggregate,
      source_batch_counts=dict(collections.Counter(r['source_batches'] for r in rows)) if revision=='ed6c166' else None,
      process1_clos=[r for r in rows if r['rank']==1 and r['core']%6<2]))
  saved.append(dict(revision=revision,trace_sha256=digest,rows=rows))
 assert totals[0]==totals[1],'per-Jetty WQE totals changed'
 out=path.parent/'eight-token-pipeline-comparison.json';out.write_text(json.dumps(saved,separators=(',',':')),encoding='utf-8')
 print(json.dumps(dict(time_reference='each core Dispatch start; last saved round only',
    old_timing='a0fc15e submit end is an approximate post-doorbell boundary; no separate URMA doorbell marker',
    per_jetty_wqe_totals_match=True,cases=cases,saved_rows=768,json_path=str(out)),separators=(',',':')))
if __name__=='__main__':main()
