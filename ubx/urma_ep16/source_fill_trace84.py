"""Verify source ready-fill batch sizes against the saved same-host delegated32 baseline."""
import argparse,collections,json,re,statistics
from pathlib import Path
from delegated64_trace84 import BASE,load


def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 revision=args['revision'];digest=args['trace_sha256'];attempt=int(args.get('attempt',2))
 assert re.fullmatch('[a-f0-9]{40}',revision) and re.fullmatch('[a-f0-9]{64}',digest)
 destination=BASE/'server84'/revision[:7]
 current=load(destination/f'bs512-urma-nda32p5-attempt{attempt}.last.trace.json',digest)
 previous=load(BASE/'server84/f0b39eb/bs512-urma-nda32p5-attempt2.last.trace.json',
  '33aa21db27abfcc5796b524df302ecad9b2ffaf0bf4d5a28fbc2c9a015894d6c')
 assert {(r['rank'],r['core']):r['wqes'] for r in previous}=={(r['rank'],r['core']):r['wqes'] for r in current}
 for row in current:
  source=row['own'];assert len(source)<=3 and all(0<n<=64 for n in source)
  later=row['later'];delegated=later[1:] if len(later)>1 and later[0]==1 else later
  assert all(n==32 for n in delegated[:-1]),(row['rank'],row['core'],later)
  assert not delegated or 0<delegated[-1]<=32
 receipt=json.loads((destination/f'bs512-urma-nda32p5-attempt{attempt}-receipt.json').read_text())
 assert receipt['passed'] and receipt['revision']==revision and receipt['trace_sha256']==digest
 def aggregate(rows,role):
  selected=[r for r in rows if r['role']==role]
  source=[n for r in selected for n in r['own']]
  return dict(batches=sum(r['batches'] for r in selected),wqes=sum(r['wqes'] for r in selected),
   source_wqes=sum(source),source_full64=sum(n==64 for n in source),
   first_db_end_us=round(statistics.mean(r['first_db_us'] for r in selected),3),
   last_db_end_us=round(statistics.mean(r['last_db_us'] for r in selected),3))
 saved=destination/'source-fill-verification.json'
 saved.write_text(json.dumps(dict(current=current,previous=previous),separators=(',',':')),encoding='utf-8')
 output=dict(trace_verified=True,per_jetty_wqes_match=True,source_max64_verified=True,delegated32_verified=True,
  time_reference='each core Dispatch start; last saved round only; source counts include ready foreign tasks',
  previous={k:aggregate(previous,k) for k in ('clos','fullmesh')},
  current={k:aggregate(current,k) for k in ('clos','fullmesh')},
  process1=[dict(core=r['core'],source=r['own'],later=r['later']) for r in current if r['rank']==1 and r['core'] in (6,7,12,13)])
 text=json.dumps(output,separators=(',',':'));assert len(text.encode())<2000
 print(text)


if __name__=='__main__':main()
