"""Inspect saved CLOS submission windows, including rank1 AIV12/13; no NPU work."""
import argparse,collections,hashlib,json,statistics
from pathlib import Path

CASES=(('bd58a44',2,'79774d1b9b0fd9b249f6987aaf97e465d37486fd59257db34603509293845736',(0,)),
       ('9cc750a',2,'26fe661614e8b96b13488adbe0671aee2e212745c9a33b4534185bf8f65bd7f1',(0,1)),
       ('a0fc15e',2,'e38080ca4a39b49deadc95da3ce59a1697954ee74fae93c09288c31d297f6af5',(0,1)))

def stats(values):
 return {'min':round(min(values),3),'mean':round(statistics.mean(values),3),
         'max':round(max(values),3)} if values else None

def summary(events,rank,core,details=False):
 spans=[e for e in events if e.get('pid')==rank and e.get('tid')==core and e.get('ph')=='X']
 dispatch=[e for e in spans if e['name']=='Dispatch'];assert len(dispatch)==1
 origin=dispatch[0]['ts']
 windows=sorted([e for e in spans if e['name']=='submit_window' and e.get('args',{}).get('token',0)>0],key=lambda e:e['ts'])
 assert all(1<=e['args']['token']<=64 for e in windows)
 count=sum(e['args']['token'] for e in windows)
 duration=sum(e['dur'] for e in windows)
 wall=windows[-1]['ts']+windows[-1]['dur']-windows[0]['ts'] if windows else 0
 nda=[e for e in spans if e['name']=='send_completion_wait']
 row={'rank':rank,'core':core,'dispatch_us':round(dispatch[0]['dur'],3),'urma_wqes':count,
      'urma_batches':len(windows),'wqes_per_batch':round(count/len(windows),3) if windows else None,
      'submit_active_us':round(duration,3),'submit_wall_us':round(wall,3),
      'between_submit_windows_us':round(wall-duration,3),
      'first_submit_us':round(windows[0]['ts']-origin,3) if windows else None,
      'last_submit_end_us':round(windows[-1]['ts']+windows[-1]['dur']-origin,3) if windows else None,
      'last_submit_to_nda_wait_us':round(nda[0]['ts']-windows[-1]['ts']-windows[-1]['dur'],3) if windows and nda else None}
 if details:
  previous=None;timeline=[]
  for e in windows:
   timeline.append([round(e['ts']-origin,3),round(e['dur'],3),e['args']['token'],
                    round(e['ts']-previous,3) if previous is not None else 0])
   previous=e['ts']+e['dur']
  row['submit_timeline_start_duration_wqes_gap_us']=timeline
  families=collections.defaultdict(list)
  for e in spans:
   if e['name'] not in ('Dispatch','submit_window'):families[e['name']].append(e)
  row['other_stages']={name:{'sum_us':round(sum(e['dur'] for e in family),3),'count':len(family),
      'first_us':round(min(e['ts'] for e in family)-origin,3),
      'last_end_us':round(max(e['ts']+e['dur'] for e in family)-origin,3)}
      for name,family in families.items() if name in ('planning','source_plan_compute','send_issue',
          'payload_stage','prepare','send_completion_wait','local_sync','wqe_encode','sq_body_publish','doorbell')}
 return row

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file');parser.parse_args()
 output=[]
 for revision,attempt,digest,lanes in CASES:
  path=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')/revision/f'bs512-urma-nda32p5-attempt{attempt}.last.trace.json'
  data=path.read_bytes();assert hashlib.sha256(data).hexdigest()==digest
  events=json.loads(data)['traceEvents']
  rows=[summary(events,rank,core) for rank in range(16) for core in range(24) if core%6 in lanes]
  lane_rows=[]
  for lane in lanes:
   selected=[row for row in rows if row['core']%6==lane]
   fields=('urma_wqes','urma_batches','wqes_per_batch','submit_active_us','submit_wall_us',
           'between_submit_windows_us','first_submit_us','last_submit_end_us','last_submit_to_nda_wait_us')
   lane_rows.append({'lane':lane+1,'fields':{field:stats([row[field] for row in selected if row[field] is not None]) for field in fields}})
  item={'revision':revision,'trace_sha_verified':True,'total_clos_wqes':sum(row['urma_wqes'] for row in rows),'lanes':lane_rows}
  if revision in ('9cc750a','a0fc15e'):
   item['process1_aiv12_13']=[summary(events,1,core,True) for core in (12,13)]
   item['same_group_other_cores']=[summary(events,1,core) for core in (14,15,16,17)]
  output.append(item)
 print(json.dumps({'cases':output},separators=(',',':')))

if __name__=='__main__':main()
