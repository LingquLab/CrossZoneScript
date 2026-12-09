"""Compare verified saved own-source-priority traces without server or NPU work."""
import argparse,collections,hashlib,json,statistics
from pathlib import Path
CASES=(('ed6c166','45b7ccc527f9ce192939dc8cec387411b65435d7647d7985eca250d8c9cf89a2'),
       ('97e5824','ccbfed1b586e6ef66ff1f5609c00c40318ac81b627ccb0da575a974068fc0cc1'))
def stats(values):
 values=sorted(values)
 return dict(count=len(values),mean=round(statistics.mean(values),3),min=round(values[0],3),max=round(values[-1],3)) if values else None

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file');p.parse_args()
 cases=[];saved=[];totals=[]
 for revision,digest in CASES:
  path=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')/revision/'bs512-urma-nda32p5-attempt2.last.trace.json'
  data=path.read_bytes();assert hashlib.sha256(data).hexdigest()==digest
  groups=collections.defaultdict(list)
  for e in json.loads(data)['traceEvents']:
   if e.get('ph')=='X' and isinstance(e.get('pid'),int) and isinstance(e.get('tid'),int) and 0<=e['pid']<16 and 0<=e['tid']<24:groups[e['pid'],e['tid']].append(e)
  assert len(groups)==384
  rows=[]
  for (rank,core),events in sorted(groups.items()):
   def spans(name):return sorted([e for e in events if e['name']==name],key=lambda e:e['ts'])
   dispatch=spans('Dispatch');assert len(dispatch)==1;origin=dispatch[0]['ts']
   loads=spans('urma_source_load_issue');ready=spans('urma_payload_ready');assert len(loads)==len(ready)==3
   db=spans('urma_doorbell');sq=[e for e in spans('submit_window') if e.get('args',{}).get('token',0)>0]
   assert sum(e['args']['token'] for e in sq)==sum(e['args']['token'] for e in db)
   source=[e for e in spans('send_issue') if e['ts']<=ready[-1]['ts']];assert source
   nda=[e for e in spans('doorbell') if e['ts']+e['dur']<=loads[0]['ts']];assert nda
   def begin(e):return e['ts']-origin
   def end(e):return e['ts']+e['dur']-origin
   before=end(nda[-1]);load_gaps=[]
   for load,finish in zip(loads,ready):
    issued=[e for e in source if e['ts']>=load['ts']+load['dur']-1e-6 and e['ts']<finish['ts']]
    assert issued;load_gaps.append(round(begin(issued[0])-end(load),3))
   wait=spans('send_completion_wait');sync=spans('local_sync');assert len(wait)==len(sync)==1
   r=dict(rank=rank,core=core,role='CLOS' if core%6<2 else 'Fullmesh' if core%6<5 else 'producer',
     dispatch_us=round(dispatch[0]['dur'],3),nda_db_end_us=round(before,3),
     first_load_start_us=round(begin(loads[0]),3),nda_to_first_load_us=round(begin(loads[0])-before,3),
     first_payload_issue_us=round(begin(source[0]),3),nda_to_first_payload_us=round(begin(source[0])-before,3),
     load_to_payload_gaps_us=load_gaps,last_source_issue_end_us=round(end(source[-1]),3),
     source_phase_end_approx_us=round(end(ready[-1]),3),
     first_urma_db_us=round(end(db[0]),3) if db else None,last_urma_db_us=round(end(db[-1]),3) if db else None,
     urma_batches=len(db),urma_wqes=sum(e['args']['token'] for e in db),
     nda_wait_begin_us=round(begin(wait[0]),3),nda_wait_us=round(wait[0]['dur'],3),
     sync_begin_us=round(begin(sync[0]),3),sync_us=round(sync[0]['dur'],3),
     first_three_urma_batches=[e['args']['token'] for e in db[:3]])
   rows.append(r)
  totals.append({(r['rank'],r['core']):r['urma_wqes'] for r in rows})
  fields=('nda_to_first_load_us','nda_to_first_payload_us','first_payload_issue_us','last_source_issue_end_us',
      'source_phase_end_approx_us','first_urma_db_us','last_urma_db_us','nda_wait_begin_us','nda_wait_us','sync_begin_us','sync_us')
  agg={role:dict(fields={f:stats([r[f] for r in rows if (role=='all' or r['role']==role) and r[f] is not None]) for f in fields},
      batch_load_to_payload_us=[stats([r['load_to_payload_gaps_us'][i] for r in rows if role=='all' or r['role']==role]) for i in range(3)],
      total_batches=sum(r['urma_batches'] for r in rows if role=='all' or r['role']==role)) for role in ('CLOS','Fullmesh','producer','all')}
  cases.append(dict(revision=revision,trace_sha_verified=True,aggregates=agg,process1=[r for r in rows if r['rank']==1 and r['core'] in (5,6,7,12,13,17)]))
  saved.append(dict(revision=revision,trace_sha256=digest,rows=rows))
 assert totals[0]==totals[1],'per-Jetty WQE totals changed'
 target=path.parent/'own-source-first-comparison.json';target.write_text(json.dumps(saved,separators=(',',':')),encoding='utf-8')
 print(json.dumps(dict(time_reference='each core Dispatch start; microseconds; last saved round only',
      per_jetty_wqe_totals_match=True,cases=cases,saved_rows=768,json_path=str(target)),separators=(',',':')))
if __name__=='__main__':main()
