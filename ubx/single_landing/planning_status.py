"""Read saved planning matrix receipts and bounded remote progress without rerunning or cleaning anything."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
candidate=cfg['candidate'];assert re.fullmatch('[0-9a-f]{40}',candidate)
namespace=Path('ep32-planning-'+candidate[:7])
state=json.loads((namespace/'matrix-state.json').read_text(encoding='utf-8'))
report={key:state[key] for key in ('candidate','status','stage','error') if key in state}
report['completed']=[{key:case[key] for key in ('revision','bs','profile_mode','slowest_rank','trace_count')}
                     for case in state.get('cases',[])]
match=re.fullmatch(r'(?:run|collect)-([0-9a-f]{7})-bs(32|64|128|256)-(full|core-total)(-attempt[0-9]+)?',state['stage'])
if match:
    short,bs,mode,suffix=match.groups();suffix=suffix or '';label=short+'-bs'+bs+'-'+mode+suffix
    directory=namespace/'cases'/label
    active=json.loads((directory/'single-active-state.json').read_text())
    receipt=directory/('single-bs'+bs+suffix+'-execution.json')
    if receipt.is_file():
        row=json.loads(receipt.read_text(encoding='utf-8'))
        report['receipt']={key:row[key] for key in ('revision','bs','status','results') if key in row}
    if state['status']!='RUNNING':
        report['local_errors']={}
        for name in ('run.stderr','collect.stderr'):
            path=directory/name
            if path.is_file() and path.stat().st_size:
                report['local_errors'][name]=path.read_text(encoding='utf-8',errors='replace')[-1400:]
    remote=r'''import json,sys
from pathlib import Path
root=Path(sys.argv[1]);bs=sys.argv[2];mode=sys.argv[3];failed=sys.argv[4]=='1';suffix=sys.argv[5] if len(sys.argv)>5 and sys.argv[5]!='none' else ''
out=root/('results-bs'+bs+'-'+mode+suffix)
directories=list(out.glob('rank*'))
lengths=[];batch_started=0;workers_passed=0;mr_errors=0
def tail(path,limit=65536):
 if not path.is_file(): return ''
 with path.open('rb') as stream:
  stream.seek(max(0,path.stat().st_size-limit))
  return stream.read(limit).decode(errors='replace')
for d in directories:
 p=d/'rounds.jsonl'
 lengths.append(sum(1 for _ in p.open()) if p.is_file() else 0)
 text=tail(d/'worker.log')
 batch_started+=int('dispatch_batch_begin node=' in text)
 workers_passed+=int('DISPATCH_PASS node=' in text)
 mr_errors+=int('RDMA MR registration failed errno=' in text)
result={'clock_models':len(list((out/'clock-calibration').glob('*.model'))),'rank_directories':len(directories),
 'rounds_min':min(lengths,default=0),'rounds_max':max(lengths,default=0),'host_result':(out/'host-result.json').is_file(),
 'dispatch_batch_started':batch_started,'workers_passed':workers_passed,'mr_errors':mr_errors}
if failed:
 p=root/('bs'+bs+'-'+mode+suffix+'-controller.log')
 if p.is_file(): result['controller_tail']=tail(p).splitlines()[-8:]
 logs=[]
 for d in directories:
  p=d/'worker.log'
  if not p.is_file(): continue
  lines=tail(p).splitlines()
  selected=[s for s in lines if any(term in s.lower() for term in ('failed','error','timeout','mismatch','exception','507046'))]
  if selected:
   logs.append({'rank':d.name,'error_lines':selected[-3:]})
   if len(logs)==2: break
 result['worker_errors']=logs
print(json.dumps(result,separators=(',',':')))
'''
    def check(item):
        host,value=item
        result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,
            'python3 - '+value['root']+' '+bs+' '+mode+' '+str(int(state['status']!='RUNNING'))+' '+(suffix or 'none')],
            input=remote.encode(),capture_output=True,timeout=30)
        return dict(host=host,exit=result.returncode,evidence=json.loads(result.stdout) if result.returncode==0 else {})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        report['hosts']=list(pool.map(check,active['hosts'].items()))
output=json.dumps(report,separators=(',',':'))
if len(output.encode())>5800:
    report['completed_count']=len(report['completed']);report['completed']=report['completed'][-2:]
    output=json.dumps(report,separators=(',',':'))
assert len(output.encode())<6500
print(output)
