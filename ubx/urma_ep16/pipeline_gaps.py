"""Inspect saved prefetch-to-payload issue gaps without NPU or server operations."""
import argparse,collections,hashlib,json,statistics
from pathlib import Path

def stats(values):
 return dict(count=len(values),min_us=round(min(values),3),mean_us=round(statistics.mean(values),3),max_us=round(max(values),3)) if values else None

def overlap(events,name,start,end):
 return sum(max(0,min(end,e['ts']+e['dur'])-max(start,e['ts'])) for e in events if e['name']==name)

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file');p.parse_args()
 path=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace\ed6c166\bs512-urma-nda32p5-attempt2.last.trace.json')
 data=path.read_bytes();assert hashlib.sha256(data).hexdigest()=='45b7ccc527f9ce192939dc8cec387411b65435d7647d7985eca250d8c9cf89a2'
 grouped=collections.defaultdict(list)
 for e in json.loads(data)['traceEvents']:
  if e.get('ph')=='X' and isinstance(e.get('pid'),int) and isinstance(e.get('tid'),int) and 0<=e['pid']<16 and 0<=e['tid']<24:
   grouped[e['pid'],e['tid']].append(e)
 rows=[]
 for (rank,core),events in sorted(grouped.items()):
  def spans(name):return sorted([e for e in events if e['name']==name],key=lambda e:e['ts'])
  dispatch=spans('Dispatch');assert len(dispatch)==1;origin=dispatch[0]['ts']
  loads=spans('urma_source_load_issue');ready=spans('urma_payload_ready');assert len(loads)==len(ready)==3
  nda=[e for e in spans('doorbell') if e['ts']+e['dur']<=loads[0]['ts']]
  initial=None
  if nda:
   begin=nda[-1]['ts']+nda[-1]['dur'];end=loads[0]['ts'];prepare=overlap(events,'prepare',begin,end)
   initial=dict(nda_doorbell_end_us=round(begin-origin,3),source_load_start_us=round(end-origin,3),gap_us=round(end-begin,3),
       address_prepare_us=round(prepare,3),unmarked_us=round(end-begin-prepare,3))
  batches=[]
  for i,(load,finish) in enumerate(zip(loads,ready)):
   start=load['ts']+load['dur']
   issues=[e for e in spans('send_issue') if e['ts']>=start-1e-6 and e['ts']+e['dur']<=finish['ts']+1e-6]
   assert 1<=len(issues)<=8
   end=issues[0]['ts'];parts={name:overlap(events,name,start,end) for name in ('urma_payload_ready','submit_window','urma_doorbell')}
   assert sum(parts.values())<=end-start+1e-6
   batches.append(dict(batch=i+1,bank=load['args']['token'],tokens=len(issues),load_end_us=round(start-origin,3),
       first_send_issue_us=round(end-origin,3),gap_us=round(end-start,3),
       previous_payload_ready_us=round(parts['urma_payload_ready'],3),owner_sq_encode_issue_us=round(parts['submit_window'],3),
       owner_doorbell_us=round(parts['urma_doorbell'],3),unmarked_us=round(end-start-sum(parts.values()),3)))
  rows.append(dict(rank=rank,core=core,role='CLOS' if core%6<2 else 'Fullmesh' if core%6<5 else 'producer',initial=initial,batches=batches))
 fields=('gap_us','previous_payload_ready_us','owner_sq_encode_issue_us','owner_doorbell_us','unmarked_us')
 aggregate=[dict(batch=i+1,fields={field:stats([r['batches'][i][field] for r in rows]) for field in fields}) for i in range(3)]
 init={role:{field:stats([r['initial'][field] for r in rows if r['initial'] and (role=='all' or r['role']==role)]) for field in ('gap_us','address_prepare_us','unmarked_us')} for role in ('CLOS','Fullmesh','producer','all')}
 saved=path.parent/'pipeline-prefetch-gaps.json';saved.write_text(json.dumps(rows,separators=(',',':')),encoding='utf-8')
 print(json.dumps(dict(trace_sha_verified=True,time_reference='each core Dispatch start; last saved round only',
      initial_gap=init,batch_gaps=aggregate,process1=[r for r in rows if r['rank']==1 and r['core'] in (5,6,7,12,13,17)],
      unmarked_scope='includes scalar descriptor construction, Prepare publication waits and owner work without a positive submission; not a measured DMA-only wait',
      saved_rows=len(rows),json_path=str(saved)),separators=(',',':')))
if __name__=='__main__':main()
