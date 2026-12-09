"""Verify saved .84 delegated64 trace and return a small structural/timing summary."""
import argparse,collections,hashlib,json,statistics
from pathlib import Path

BASE=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')

def load(path,digest):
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
  db=spans('urma_doorbell');sq=[e for e in spans('submit_window') if e.get('args',{}).get('token',0)>0]
  assert sum(e['args']['token'] for e in db)==sum(e['args']['token'] for e in sq)
  own=[e['args']['token'] for e in db if end(e)<=end(ready[-1])+1e-6]
  later=[e['args']['token'] for e in db if end(e)>end(ready[-1])+1e-6]
  rows.append(dict(rank=rank,core=core,role='clos' if core%6<2 else 'fullmesh' if core%6<5 else 'producer',
   own=own,later=later,wqes=sum(e['args']['token'] for e in db),batches=len(db),
   first_db_us=end(db[0]) if db else None,last_db_us=end(db[-1]) if db else None))
 return rows

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file');p.parse_args()
 current=load(BASE/'server84/987ed6b/bs512-urma-nda32p5-attempt1.last.trace.json',
  '1518334325fc0e8b643b4d0f3eb6fe896191f28254df154ac9017c701307845d')
 previous=load(BASE/'c3521a7/bs512-urma-nda32p5-attempt3.last.trace.json',
  '51847711b7968fa668e19150db55a187f6aa4ada0736002dc9d8281c767f1568')
 assert {(r['rank'],r['core']):(r['own'],r['wqes']) for r in previous}=={(r['rank'],r['core']):(r['own'],r['wqes']) for r in current}
 for row in current:
  later=row['later'];delegated=later[1:] if len(later)>1 and later[0]==1 else later
  assert all(n==64 for n in delegated[:-1]),(row['rank'],row['core'],later)
  assert not delegated or 1<=delegated[-1]<=64
 def aggregate(rows,role):
  selected=[r for r in rows if r['role']==role]
  return dict(batches=sum(r['batches'] for r in selected),wqes=sum(r['wqes'] for r in selected),
   first_db_us=round(statistics.mean(r['first_db_us'] for r in selected),3),
   last_db_us=round(statistics.mean(r['last_db_us'] for r in selected),3))
 saved=BASE/'server84/987ed6b/delegated64-verification.json'
 saved.write_text(json.dumps({'current':current,'previous':previous},separators=(',',':')))
 output=dict(trace_verified=True,own_source_batches_match=True,per_jetty_wqes_match=True,delegated64_verified=True,
  old188={k:{'batches':aggregate(previous,k)['batches']} for k in ('clos','fullmesh')},
  current84={k:aggregate(current,k) for k in ('clos','fullmesh')},
  process1=[{'core':r['core'],'own':r['own'],'later':r['later']} for r in current if r['rank']==1 and r['core'] in (6,7,12,13)])
 text=json.dumps(output,separators=(',',':'));assert len(text.encode())<1800
 print(text)

if __name__=='__main__':main()
