"""Count the first three URMA submissions per sender from a verified saved trace."""
import argparse,collections,csv,hashlib,json,statistics
from pathlib import Path

REVISION='a0fc15e'
DIGEST='e38080ca4a39b49deadc95da3ce59a1697954ee74fae93c09288c31d297f6af5'

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file');parser.parse_args()
 path=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')/REVISION/'bs512-urma-nda32p5-attempt2.last.trace.json'
 data=path.read_bytes();assert hashlib.sha256(data).hexdigest()==DIGEST
 starts={};windows=collections.defaultdict(list)
 for event in json.loads(data)['traceEvents']:
  rank,core=event.get('pid'),event.get('tid')
  if not isinstance(rank,int) or not isinstance(core,int) or not 0<=rank<16 or not 0<=core<24 or event.get('ph')!='X':continue
  key=(rank,core)
  if event['name']=='Dispatch':starts[key]=event['ts']
  elif event['name']=='submit_window' and event.get('args',{}).get('token',0)>0:
   count=event['args']['token'];assert core%6<5 and 1<=count<=64
   windows[key].append(event)
 assert len(starts)==384
 rows=[];flat=[];clos=[[],[],[]]
 for rank in range(16):
  for core in range(24):
   key=(rank,core);origin=starts[key];events=sorted(windows[key],key=lambda event:event['ts'])
   role=('CLOS '+str(core%6)) if core%6<2 else ('Fullmesh XOR'+str(core%6-1)) if core%6<5 else 'producer'
   first=[{'wqes':event['args']['token'],'end_us':round(event['ts']+event['dur']-origin,3),
           'end_clock_us':round(event['ts']+event['dur'],3)} for event in events[:3]]
   full=[event for event in events if event['args']['token']==64]
   row={'rank':rank,'core':core,'role':role,'total_wqes':sum(event['args']['token'] for event in events),
        'total_batches':len(events),'first_three_batches':first,
        'first_three_full64_end_us':[round(event['ts']+event['dur']-origin,3) for event in full[:3]]}
   if core%6<2:
    assert len(first)==3 and all(batch['wqes']==64 for batch in first)
    for index,batch in enumerate(first):clos[index].append((batch['end_us'],rank,core))
   rows.append(row)
   record={name:row[name] for name in ('rank','core','role','total_wqes','total_batches')}
   for index in range(3):
    for field in ('wqes','end_us','end_clock_us'):
     record[f'batch{index+1}_{field}']=first[index][field] if index<len(first) else ''
    record[f'full64_batch{index+1}_end_us']=row['first_three_full64_end_us'][index] if index<len(full[:3]) else ''
   flat.append(record)
 aggregate=[]
 for index,values in enumerate(clos):
  last=max(values)
  aggregate.append({'batch':index+1,'count':len(values),'min_end_us':min(value[0] for value in values),
       'mean_end_us':round(statistics.mean(value[0] for value in values),3),'max_end_us':last[0],
       'last_rank_core':[last[1],last[2]]})
 csv_path=path.parent/'first-three-urma-batches-ranks16.csv'
 with csv_path.open('w',newline='',encoding='utf-8-sig') as file:
  writer=csv.DictWriter(file,fieldnames=list(flat[0]));writer.writeheader();writer.writerows(flat)
 json_path=path.parent/'first-three-urma-batches-ranks16.json'
 json_path.write_text(json.dumps({'revision':REVISION,'trace_sha256':DIGEST,'rows':rows},separators=(',',':')),encoding='utf-8')
 print(json.dumps({'revision':REVISION,'trace_sha_verified':True,'time_reference':'each core Dispatch start; microseconds',
    'process1':[row for row in rows if row['rank']==1],'clos_all_ranks':aggregate,
    'saved_rows':len(rows),'csv_path':str(csv_path),'json_path':str(json_path)},separators=(',',':')))

if __name__=='__main__':main()
