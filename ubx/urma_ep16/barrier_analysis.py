"""Inspect saved rank1 group2/group4 completion and local barrier timing only."""
import argparse,collections,hashlib,json
from pathlib import Path

CASES=(('9cc750a','26fe661614e8b96b13488adbe0671aee2e212745c9a33b4534185bf8f65bd7f1'),
       ('a0fc15e','e38080ca4a39b49deadc95da3ce59a1697954ee74fae93c09288c31d297f6af5'))

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file');parser.parse_args()
 output=[]
 for revision,digest in CASES:
  path=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')/revision/'bs512-urma-nda32p5-attempt2.last.trace.json'
  data=path.read_bytes();assert hashlib.sha256(data).hexdigest()==digest
  spans=collections.defaultdict(list)
  for event in json.loads(data)['traceEvents']:
   if event.get('pid')==1 and isinstance(event.get('tid'),int) and 0<=event['tid']<56 and event.get('ph')=='X':
    spans[event['tid']].append(event)
  cores=[];barriers=[]
  for core in range(56):
   events=spans[core];dispatch=[event for event in events if event['name']=='Dispatch'];assert len(dispatch)==1
   origin=dispatch[0]['ts']
   sync=[event for event in events if event['name']=='local_sync']
   for event in sync:
    barriers.append({'core':core,'start_clock_us':round(event['ts'],3),
                     'end_clock_us':round(event['ts']+event['dur'],3),'duration_us':round(event['dur'],3)})
   if core not in (6,7,18,19):continue
   windows=[event for event in events if event['name']=='submit_window' and event.get('args',{}).get('token',0)>0]
   row={'core':core,'dispatch_start_clock_us':round(origin,3),'dispatch_duration_us':round(dispatch[0]['dur'],3),
        'last_urma_submit_end_clock_us':round(max(event['ts']+event['dur'] for event in windows),3)}
   for name in ('send_completion_wait','local_sync'):
    family=[event for event in events if event['name']==name]
    row[name]=[{'start_clock_us':round(event['ts'],3),'end_clock_us':round(event['ts']+event['dur'],3),
                'duration_us':round(event['dur'],3)} for event in family]
   cores.append(row)
  barriers.sort(key=lambda row:row['start_clock_us'])
  output.append({'revision':revision,'trace_sha_verified':True,'rank1_group2_group4':cores,
                 'rank1_local_sync_core_count':len({row['core'] for row in barriers}),
                 'last_10_local_sync_entries':barriers[-10:]})
 print(json.dumps({'cases':output},separators=(',',':')))

if __name__=='__main__':main()
