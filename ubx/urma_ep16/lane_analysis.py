"""Summarize saved BS512 trace by sender lane without rerunning hardware work."""
import argparse,collections,hashlib,json,re,statistics
from pathlib import Path

def stat(values):
 return {'count':len(values),'mean_us':round(statistics.mean(values),3),'max_us':round(max(values),3)} if values else None

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);a=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
 revision=a.get('revision','d0004a7f6b624afead78a1b10758da8777877dc1');attempt=int(a.get('attempt',1))
 digest=a.get('trace_sha256','691e1e37914dd714ef9b2b2af4993eb524ed7085c3bfed77a4c6bcb48db611a3')
 assert re.fullmatch('[0-9a-f]{40}',revision) and re.fullmatch('[0-9a-f]{64}',digest) and 1<=attempt<=99
 path=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')/revision[:7]/f'bs512-urma-nda32p5-attempt{attempt}.last.trace.json'
 data=path.read_bytes();assert hashlib.sha256(data).hexdigest()==digest
 events=json.loads(data)['traceEvents'];spans=collections.defaultdict(lambda:collections.defaultdict(list));markers=collections.defaultdict(lambda:collections.defaultdict(list))
 for e in events:
  rank,core=e.get('pid'),e.get('tid')
  if not isinstance(rank,int) or not isinstance(core,int) or not (0<=rank<16 and 0<=core<24):continue
  key=(rank,core)
  if e.get('ph')=='X':spans[key][e['name']].append((e['ts'],e['dur'],e.get('args',{})))
  elif e.get('ph')=='i' and 'event' in e.get('args',{}):markers[key][e['args']['event']].append(e['ts'])
 rows=[]
 for lane in range(6):
  keys=[(r,c) for r in range(16) for c in range(lane,24,6)];names=('Dispatch','planning','source_plan_compute','payload_stage','plan_to_submit','prepare','submit_window','send_issue','send_completion_wait','cq_poll','UB_reuse_wait','local_sync','watch_window','wqe_encode','doorbell','sq_body_publish')
  if a.get('compact'):names=('Dispatch','planning','submit_window','send_issue','send_completion_wait','local_sync')
  stages={}
  for name in names:
   totals=[sum(span[1] for span in spans[k].get(name,[])) for k in keys]
   individual=[s[1] for k in keys for s in spans[k].get(name,[])]
   if individual:stages[name]={'per_core':stat(totals),'single_max_us':round(max(individual),3),'spans':len(individual)}
  rows.append({'lane':lane+1,'cores':list(range(lane,24,6)),'stages':stages})
 examples=[]
 for rank in (0,):
  for core in (0,1,2,3,4,5,11,17,23):
   key=(rank,core);dispatch=spans[key].get('Dispatch',[])
   origin=dispatch[0][0] if dispatch else 0
   stages=[]
   for name in ('Dispatch','payload_stage','planning','send_issue','submit_window','send_completion_wait','cq_poll','UB_reuse_wait','local_sync','watch_window'):
    blocks=spans[key].get(name,[])
    if blocks:stages.append({'name':name,'sum_us':round(sum(x[1] for x in blocks),3),'count':len(blocks),'first_start_us':round(min(x[0] for x in blocks)-origin,3),'last_end_us':round(max(x[0]+x[1] for x in blocks)-origin,3)})
   points={str(m):[round(t-origin,3) for t in markers[key].get(m,[])[:2]] for m in (38,39,64,65,1546,1547,1000,1001)}
   examples.append({'rank':rank,'core':core,'stages':stages,'markers':points})
 # Keep compact output: stage families with no matching events are omitted.
 print(json.dumps({'revision':revision,'trace_sha_verified':True,'lanes':rows,'examples':[] if a.get('compact') else examples},separators=(',',':')))
if __name__=='__main__':main()
