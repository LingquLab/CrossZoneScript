"""Compare final URMA submission timestamps from two verified saved traces only."""
import argparse,hashlib,json,statistics
from pathlib import Path

CASES=(('9cc750a','26fe661614e8b96b13488adbe0671aee2e212745c9a33b4534185bf8f65bd7f1'),
       ('a0fc15e','e38080ca4a39b49deadc95da3ce59a1697954ee74fae93c09288c31d297f6af5'))

def stats(values):
 ordered=sorted(values)
 def percentile(p):
  position=(len(ordered)-1)*p;lower=int(position);upper=min(lower+1,len(ordered)-1)
  return ordered[lower]+(ordered[upper]-ordered[lower])*(position-lower)
 return {'count':len(values),'mean_us':round(statistics.mean(values),3),
         'median_us':round(percentile(.5),3),'p95_us':round(percentile(.95),3),
         'max_us':round(max(values),3)}

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file');parser.parse_args()
 tables=[];cases=[]
 for revision,digest in CASES:
  path=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')/revision/'bs512-urma-nda32p5-attempt2.last.trace.json'
  data=path.read_bytes();assert hashlib.sha256(data).hexdigest()==digest
  starts={};last={}
  for event in json.loads(data)['traceEvents']:
   rank,core=event.get('pid'),event.get('tid')
   if not isinstance(rank,int) or not isinstance(core,int) or not 0<=rank<16 or not 0<=core<24 or event.get('ph')!='X':continue
   key=(rank,core)
   if event['name']=='Dispatch':starts[key]=event['ts']
   elif event['name']=='submit_window' and event.get('args',{}).get('token',0)>0:
    assert core%6<5
    last[key]=max(last.get(key,float('-inf')),event['ts']+event['dur'])
  table={key:last[key]-starts[key] for key in last};tables.append(table)
  groups={}
  for name,selected in [('clos',[key for key in table if key[1]%6<2]),
                        ('fullmesh',[key for key in table if 2<=key[1]%6<5]),('all',list(table))]:
   groups[name]=stats([table[key] for key in selected])
   maximum=max(selected,key=lambda key:table[key])
   groups[name]['last_rank_core']=list(maximum)
  cases.append({'revision':revision,'trace_sha_verified':True,'last_submit_relative_to_own_dispatch':groups})
 old,new=tables;assert old.keys()==new.keys()
 output={'cases':cases,'process1_clos':[],'paired_changes':{}}
 for core in (0,1,6,7,12,13,18,19):
  key=(1,core);output['process1_clos'].append({'core':core,'old_us':round(old[key],3),
      'new_us':round(new[key],3),'new_minus_old_us':round(new[key]-old[key],3)})
 for name,keys in [('clos',[key for key in old if key[1]%6<2]),('all',list(old))]:
  deltas=[new[key]-old[key] for key in keys]
  output['paired_changes'][name]={'earlier':sum(value<-.001 for value in deltas),
      'later':sum(value>.001 for value in deltas),'within_1ns':sum(abs(value)<=.001 for value in deltas),
      'new_minus_old':stats(deltas)}
 print(json.dumps(output,separators=(',',':')))

if __name__=='__main__':main()
