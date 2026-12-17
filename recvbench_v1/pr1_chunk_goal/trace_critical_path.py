"""Summarize existing verified timer records; never launch or query devices."""
import argparse,json,os,re,statistics
from collections import defaultdict
from pathlib import Path

def describe(values):
 values=sorted(values);n=len(values);p=(n-1)*.95;i=int(p)
 return dict(count=n,mean=statistics.mean(values),median=statistics.median(values),p95=values[i]+(values[min(i+1,n-1)]-values[i])*(p-i),max=values[-1])

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 assert json.loads(p.parse_args().args_file.read_text())=={}
 base=Path.home()/'Desktop/URMA技术报告/megamoe/recv_block_bench_20261217_5acbd76/ep64-balanced'
 if os.name=='nt':base=Path('\\\\?\\'+str(base.absolute()))
 reports={}
 for variant,name in [('r8','candidate-r8'),('merged','candidate-pr1-goal-a001'),('chunk','candidate-pr1-chunk-a002')]:
  root=base/name;proof=json.loads((root/'preservation.json').read_text());assert proof['all_sha256_verified']
  durations=defaultdict(list);ends=defaultdict(list);first=defaultdict(list)
  for rank in range(64):
   for sample in range(3):
    path=root/f'rank{rank:04d}'/f'timer-trace-{sample}'/f'rank{rank:04d}_timer.json'
    data=json.loads(path.read_text());assert data['metadata']['timer_protocol']==5
    local=defaultdict(list)
    for event in data['traceEvents']:
     if event.get('ph')!='X':continue
     event_name=re.sub(r'_\d+$','',event['name'])
     durations[event_name].append(float(event['dur']))
     local[event_name].append(float(event['ts'])+float(event['dur']))
    for key,values in local.items():ends[key].append(max(values));first[key].append(min(values))
  reports[variant]={key:dict(duration=describe(values),last_end=describe(ends[key]),first_end=describe(first[key])) for key,values in durations.items()}
 output=base/'comparison-pr1-chunk-a002/critical-path-summary.json';output.write_text(json.dumps(reports,indent=2))
 print(json.dumps(dict(scope='Saved verified timer records only; timestamps retain the original timer origin; no replay',variants=reports)))

if __name__=='__main__':main()
