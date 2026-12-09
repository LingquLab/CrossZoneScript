"""Verify saved mixed-tail request counts and URMA-before-MEM issue ordering on .84."""
import argparse,collections,hashlib,json,re,statistics
from pathlib import Path
from delegated64_trace84 import BASE


def load(path,digest,source_limit=64):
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
  def end(e):return e['ts']+e['dur']-origin
  ready=spans('urma_payload_ready');assert len(ready)==3
  db=spans('urma_doorbell');mem=spans('urma_mem_tail_issue');assert len(mem)<=1
  sq=[e for e in spans('submit_window') if e.get('args',{}).get('token',0)>0]
  urma=sum(e['args']['token'] for e in db);assert urma==sum(e['args']['token'] for e in sq)
  count=sum(e['args']['token'] for e in mem)
  if mem:
   assert 1<=count<=30 and db[-1]['args']['token']==1
   assert mem[0]['ts']>=db[-1]['ts']+db[-1]['dur']-1e-6
   assert end(mem[0])<=end(dispatch[0])+1e-6
  source=[e['args']['token'] for e in db if end(e)<=end(ready[-1])+1e-6]
  later=[e['args']['token'] for e in db if end(e)>end(ready[-1])+1e-6]
  assert len(source)<=3 and all(0<n<=source_limit for n in source)
  rows.append(dict(rank=rank,core=core,role='clos' if core%6<2 else 'fullmesh' if core%6<5 else 'producer',
   source=source,source_db_end_us=[round(end(e),3) for e in db if end(e)<=end(ready[-1])+1e-6],
   later=later,urma_wqes=urma,mem_requests=count,batches=len(db),
   first_db_us=end(db[0]) if db else None,last_db_us=end(db[-1]) if db else None,
   mem_issue_end_us=end(mem[0]) if mem else None,mem_issue_us=mem[0]['dur'] if mem else None))
 return rows


def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 revision=args['revision'];digest=args['trace_sha256'];attempt=int(args.get('attempt',2))
 assert re.fullmatch('[a-f0-9]{40}',revision) and re.fullmatch('[a-f0-9]{64}',digest)
 destination=BASE/'server84'/revision[:7]
 current=load(destination/f'bs512-urma-nda32p5-attempt{attempt}.last.trace.json',digest)
 previous=load(BASE/'server84/ff5e91d/bs512-urma-nda32p5-attempt2.last.trace.json',
  'e50c3fa05ea0e4509367d8840b6acdddb507979d69d47ddea88783191161995e')
 assert {(r['rank'],r['core']):r['urma_wqes'] for r in previous}=={(r['rank'],r['core']):r['urma_wqes']+r['mem_requests'] for r in current}
 assert sum(r['urma_wqes']+r['mem_requests'] for r in current)==58978
 for row in current:
  later=row['later'];body=later[1:] if len(later)>1 and later[0]==1 else later
  assert all(n==32 for n in body[:-1]) and (not body or body[-1] in (1,32))
 def aggregate(rows,role):
  selected=[r for r in rows if r['role']==role]
  mem=[r for r in selected if r['mem_requests']]
  return dict(urma_wqes=sum(r['urma_wqes'] for r in selected),mem_requests=sum(r['mem_requests'] for r in selected),
   urma_batches=sum(r['batches'] for r in selected),mem_owners=len(mem),
   first_db_us=round(statistics.mean(r['first_db_us'] for r in selected),3),
   last_db_us=round(statistics.mean(r['last_db_us'] for r in selected),3),
   mem_issue_mean_us=round(statistics.mean(r['mem_issue_us'] for r in mem),3) if mem else None)
 (destination/'mixed-tail-verification.json').write_text(json.dumps(dict(current=current,previous=previous),separators=(',',':')),encoding='utf-8')
 output=dict(trace_verified=True,per_jetty_urma_plus_mem_match=True,urma_before_mem_issue_verified=True,source_max64_verified=True,
  time_reference='each core Dispatch start; last saved round; MEM span is issue, not transfer completion',
  previous={k:aggregate(previous,k) for k in ('clos','fullmesh')},current={k:aggregate(current,k) for k in ('clos','fullmesh')},
  process1=[{k:r[k] for k in ('core','source','later','mem_requests','mem_issue_end_us')} for r in current if r['rank']==1 and r['core'] in (6,7,12,13)])
 text=json.dumps(output,separators=(',',':'));assert len(text.encode())<2400
 print(text)


if __name__=='__main__':main()
