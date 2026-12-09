"""Compare saved, hash-verified traces for owner initialization during payload copies.

Read green-local traces only; save per-core rows and return bounded summaries.
"""
import argparse,collections,hashlib,json,statistics
from pathlib import Path

BASE=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')
OLD=('97e5824',2,'ccbfed1b586e6ef66ff1f5609c00c40318ac81b627ccb0da575a974068fc0cc1')

def stats(values):
 values=sorted(values)
 if not values:return None
 return dict(count=len(values),mean=round(statistics.mean(values),3),
   p95=round(values[min(len(values)-1,int((len(values)-1)*.95))],3),max=round(values[-1],3))

def analyze(revision,attempt,digest):
 path=BASE/revision/f'bs512-urma-nda32p5-attempt{attempt}.last.trace.json'
 data=path.read_bytes();assert hashlib.sha256(data).hexdigest()==digest
 groups=collections.defaultdict(list)
 for e in json.loads(data)['traceEvents']:
  if e.get('ph')=='X' and isinstance(e.get('pid'),int) and isinstance(e.get('tid'),int) and 0<=e['pid']<16 and 0<=e['tid']<24:
   groups[e['pid'],e['tid']].append(e)
 assert len(groups)==384
 rows=[]
 for (rank,core),events in sorted(groups.items()):
  def spans(name):return sorted((e for e in events if e['name']==name),key=lambda e:e['ts'])
  dispatch=spans('Dispatch');assert len(dispatch)==1;origin=dispatch[0]['ts']
  def begin(e):return e['ts']-origin
  def end(e):return e['ts']+e['dur']-origin
  loads=spans('urma_source_load_issue');ready=spans('urma_payload_ready')
  assert len(loads)==len(ready)==3
  issues=spans('send_issue');source=[e for e in issues if e['ts']<=ready[-1]['ts']];assert source
  first=[e for e in source if e['ts']<ready[0]['ts']];assert len(first)==8
  db=spans('urma_doorbell')
  sq=[e for e in spans('submit_window') if e.get('args',{}).get('token',0)>0]
  assert sum(e['args']['token'] for e in sq)==sum(e['args']['token'] for e in db)
  previous=[e for e in issues if db and e['ts']+e['dur']<=db[0]['ts']];assert not db or previous
  nda=[e for e in spans('doorbell') if e['ts']+e['dur']<=loads[0]['ts']];assert nda
  wait=spans('send_completion_wait');sync=spans('local_sync');assert len(wait)==len(sync)==1
  source_db=[e['args']['token'] for e in db if end(e)<=end(ready[-1])+1e-6]
  after_source_db=[e['args']['token'] for e in db if end(e)>end(ready[-1])+1e-6]
  rows.append(dict(rank=rank,core=core,role='CLOS' if core%6<2 else 'Fullmesh' if core%6<5 else 'producer',
   dispatch_us=round(dispatch[0]['dur'],3),nda_to_first_load_us=round(begin(loads[0])-end(nda[-1]),3),
   first_payload_us=round(begin(first[0]),3),first_load_to_payload_us=round(begin(first[0])-end(loads[0]),3),
   first_batch_send_issue_sum_us=round(sum(e['dur'] for e in first),3),
   first_batch_send_issue_wall_us=round(end(first[-1])-begin(first[0]),3),
   first_batch_last_send_issue_end_us=round(end(first[-1]),3),
   last_source_send_issue_end_us=round(end(source[-1]),3),
   first_urma_db_us=round(end(db[0]),3) if db else None,
   first_payload_to_first_db_us=round(end(db[0])-begin(first[0]),3) if db else None,
   preceding_send_issue_to_first_db_us=round(end(db[0])-end(previous[-1]),3) if db else None,
   last_urma_db_us=round(end(db[-1]),3) if db else None,
   nda_wait_start_us=round(begin(wait[0]),3),nda_wait_us=round(wait[0]['dur'],3),
   sync_start_us=round(begin(sync[0]),3),sync_us=round(sync[0]['dur'],3),
   wqes=sum(e['args']['token'] for e in db),batches=len(db),
   source_wqe_counts=source_db,after_source_wqe_counts=after_source_db,
   first_three_wqe_counts=[e['args']['token'] for e in db[:3]]))
 fields=tuple(k for k in rows[0] if k.endswith('_us'))
 aggregates={role:dict(fields={k:stats([r[k] for r in rows if (role=='all' or r['role']==role) and r[k] is not None]) for k in fields},
   wqes=sum(r['wqes'] for r in rows if role=='all' or r['role']==role),
   batches=sum(r['batches'] for r in rows if role=='all' or r['role']==role)) for role in ('CLOS','Fullmesh','producer','all')}
 return dict(revision=revision,trace_sha256=digest,trace_sha_verified=True,rows=rows,aggregates=aggregates)

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
 revision=args['revision'];attempt=int(args['attempt']);digest=args['trace_sha256']
 receipt=json.loads((BASE/revision/f'bs512-urma-nda32p5-attempt{attempt}-receipt.json').read_text(encoding='utf-8'))
 assert receipt['passed'] and receipt['revision'].startswith(revision) and receipt['trace_sha256']==digest
 baseline=(args['baseline_revision'],int(args['baseline_attempt']),args['baseline_trace_sha256']) if 'baseline_revision' in args else OLD
 cases=[analyze(*baseline),analyze(revision,attempt,digest)]
 totals=[{(r['rank'],r['core']):r['wqes'] for r in c['rows']} for c in cases]
 assert totals[0]==totals[1],'per-Jetty WQE totals changed'
 source_batches=[{(r['rank'],r['core']):r['source_wqe_counts'] for r in c['rows']} for c in cases]
 assert source_batches[0]==source_batches[1],'own-source batch counts changed'
 if args.get('require_delegated64'):
  for row in cases[1]['rows']:
   counts=row['after_source_wqe_counts']
   # Source's held real request is flushed alone before the first foreign request.
   delegated=counts[1:] if len(counts)>1 and counts[0]==1 else counts
   assert all(n==64 for n in delegated[:-1]),(row['rank'],row['core'],counts)
   assert not delegated or 1<=delegated[-1]<=64
 target=BASE/revision/'owner-overlap-comparison.json'
 target.write_text(json.dumps(cases,separators=(',',':')),encoding='utf-8')
 result=[]
 for c in cases:
  result.append({k:v for k,v in c.items() if k!='rows'})
  result[-1]['process1']=[r for r in c['rows'] if r['rank']==1 and r['core'] in (6,7,12,13)]
 print(json.dumps(dict(time_reference='each core Dispatch start; microseconds; last saved round only',
  note='send_issue spans include Scalar owner preparation in new candidate; shorter post-issue gap alone does not prove an earlier doorbell',
  delegated64_verified=bool(args.get('require_delegated64')),
  per_jetty_wqe_totals_match=True,own_source_batches_match=True,cases=result,saved_rows=768,json_path=str(target)),separators=(',',':')))

if __name__=='__main__':main()
