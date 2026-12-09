"""Compare saved source128 and source64 mixed-tail traces without launching server work."""
import argparse,json,re,statistics
from pathlib import Path
from mem_tail_trace84 import BASE,load


def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 revision=args['revision'];digest=args['trace_sha256'];attempt=int(args.get('attempt',2))
 assert re.fullmatch('[a-f0-9]{40}',revision) and re.fullmatch('[a-f0-9]{64}',digest)
 destination=BASE/'server84'/revision[:7]
 current=load(destination/f'bs512-urma-nda32p5-attempt{attempt}.last.trace.json',digest,128)
 previous=load(BASE/'server84/7e8aba1/bs512-urma-nda32p5-attempt2.last.trace.json',
  'f0a9badaea075203f23e67335ad45d2b5ab4cc6f5a2db39035b8891ce6dfb235')
 def totals(rows):return {(r['rank'],r['core']):r['urma_wqes']+r['mem_requests'] for r in rows}
 assert totals(previous)==totals(current) and sum(totals(current).values())==58978
 assert any(n>64 for r in current for n in r['source'])
 for row in current:
  later=row['later'];body=later[1:] if len(later)>1 and later[0]==1 else later
  assert all(n==32 for n in body[:-1]) and (not body or body[-1] in (1,32))
 def aggregate(rows,role):
  selected=[r for r in rows if r['role']==role]
  source=[n for r in selected for n in r['source']]
  return dict(urma_wqes=sum(r['urma_wqes'] for r in selected),mem_requests=sum(r['mem_requests'] for r in selected),
   urma_batches=sum(r['batches'] for r in selected),source_wqes=sum(source),source_full128=sum(n==128 for n in source),
   first_db_us=round(statistics.mean(r['first_db_us'] for r in selected),3),
   last_db_us=round(statistics.mean(r['last_db_us'] for r in selected),3))
 (destination/'source128-verification.json').write_text(json.dumps(dict(current=current,previous=previous),separators=(',',':')),encoding='utf-8')
 output=dict(trace_verified=True,per_jetty_total_requests_match=True,source_max128_verified=True,delegated32_verified=True,
  time_reference='each core Dispatch start; last saved round; MEM span is issue only',
  previous64={k:aggregate(previous,k) for k in ('clos','fullmesh')},current128={k:aggregate(current,k) for k in ('clos','fullmesh')},
  process1=[{k:r[k] for k in ('core','source','source_db_end_us','later','mem_requests')} for r in current if r['rank']==1 and r['core'] in (6,7,12,13)])
 text=json.dumps(output,separators=(',',':'));assert len(text.encode())<2300
 print(text)


if __name__=='__main__':main()
