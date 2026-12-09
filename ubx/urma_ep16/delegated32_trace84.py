"""Compare saved .84 delegated32 and delegated64 traces without launching server work."""
import argparse,hashlib,json,re,statistics
from delegated64_trace84 import BASE,load


def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 from pathlib import Path
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 revision=args['revision'];digest=args['trace_sha256'];attempt=int(args.get('attempt',1))
 assert re.fullmatch('[a-f0-9]{40}',revision) and re.fullmatch('[a-f0-9]{64}',digest)
 destination=BASE/'server84'/revision[:7]
 path=destination/f'bs512-urma-nda32p5-attempt{attempt}.last.trace.json'
 current=load(path,digest)
 previous=load(BASE/'server84/987ed6b/bs512-urma-nda32p5-attempt1.last.trace.json',
  '1518334325fc0e8b643b4d0f3eb6fe896191f28254df154ac9017c701307845d')
 assert {(r['rank'],r['core']):(r['own'],r['wqes']) for r in previous}=={(r['rank'],r['core']):(r['own'],r['wqes']) for r in current}
 for rows,full in ((previous,64),(current,32)):
  for row in rows:
   later=row['later'];delegated=later[1:] if len(later)>1 and later[0]==1 else later
   assert all(n==full for n in delegated[:-1]),(row['rank'],row['core'],later)
   assert not delegated or 1<=delegated[-1]<=full
 def aggregate(rows,role):
  selected=[r for r in rows if r['role']==role]
  return dict(batches=sum(r['batches'] for r in selected),wqes=sum(r['wqes'] for r in selected),
   first_db_end_us=round(statistics.mean(r['first_db_us'] for r in selected),3),
   last_db_end_us=round(statistics.mean(r['last_db_us'] for r in selected),3))
 # Check both endpoints of the actual doorbell span. SQ counts are checked by load().
 data=path.read_bytes();assert hashlib.sha256(data).hexdigest()==digest
 spans=[e for e in json.loads(data)['traceEvents'] if e.get('ph')=='X' and e.get('name')=='urma_doorbell']
 assert len(spans)==sum(r['batches'] for r in current)
 assert all(e['dur']>=0 and 0<e['args']['token']<=64 for e in spans)
 receipt=json.loads((destination/f'bs512-urma-nda32p5-attempt{attempt}-receipt.json').read_text())
 assert receipt['passed'] and receipt['revision']==revision and receipt['trace_sha256']==digest
 saved=destination/'delegated32-verification.json'
 saved.write_text(json.dumps(dict(current=current,previous=previous),separators=(',',':')),encoding='utf-8')
 output=dict(trace_verified=True,own_source_batches_match=True,per_jetty_wqes_match=True,delegated32_verified=True,
  time_reference='each core Dispatch start; last saved round only; new doorbell span excludes SQ counter updates',
  old64={k:aggregate(previous,k) for k in ('clos','fullmesh')},
  new32={k:aggregate(current,k) for k in ('clos','fullmesh')},
  doorbell_span_mean_us=round(statistics.mean(e['dur'] for e in spans),4),
  process1=[{'core':r['core'],'own':r['own'],'later':r['later']} for r in current if r['rank']==1 and r['core'] in (6,7,12,13)])
 text=json.dumps(output,separators=(',',':'));assert len(text.encode())<2000
 print(text)


if __name__=='__main__':main()
