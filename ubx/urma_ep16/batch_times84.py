"""Extract URMA doorbell batch times from a verified saved trace; no server commands."""
import argparse,collections,hashlib,json,re
from pathlib import Path
from delegated64_trace84 import BASE


def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 revision=args['revision'];digest=args['trace_sha256'];attempt=int(args['attempt'])
 assert re.fullmatch('[a-f0-9]{40}',revision) and re.fullmatch('[a-f0-9]{64}',digest)
 destination=BASE/'server84'/revision[:7]
 data=(destination/f'bs512-urma-nda32p5-attempt{attempt}.last.trace.json').read_bytes()
 assert hashlib.sha256(data).hexdigest()==digest
 groups=collections.defaultdict(list)
 for event in json.loads(data)['traceEvents']:
  if event.get('ph')=='X' and isinstance(event.get('pid'),int) and isinstance(event.get('tid'),int) and 0<=event['pid']<16 and 0<=event['tid']<24:
   groups[event['pid'],event['tid']].append(event)
 assert len(groups)==384
 rows=[]
 for (rank,core),events in sorted(groups.items()):
  dispatch=[e for e in events if e['name']=='Dispatch'];assert len(dispatch)==1
  origin=dispatch[0]['ts']
  batches=[[e['args']['token'],round(e['ts']-origin,3),round(e['ts']+e['dur']-origin,3)]
   for e in sorted(events,key=lambda x:x['ts']) if e['name']=='urma_doorbell']
  rows.append(dict(rank=rank,core=core,batches=batches))
 assert sum(b[0] for row in rows for b in row['batches'])==58978
 (destination/'urma-batch-times.json').write_text(json.dumps(rows,separators=(',',':')),encoding='utf-8')
 selected=[r for r in rows if r['rank']==int(args.get('rank',1)) and r['core'] in args.get('cores',[6,7,12,13])]
 result=dict(trace_verified=True,time_reference='microseconds from each core Dispatch start; last saved round',
  columns=['wqes','doorbell_begin_us','doorbell_end_us'],rows=selected)
 text=json.dumps(result,separators=(',',':'));assert len(text.encode())<2400
 print(text)


if __name__=='__main__':main()
