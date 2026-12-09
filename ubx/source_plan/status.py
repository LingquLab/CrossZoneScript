"""Read retained preparation or BS32 state without starting or retrying work."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
namespace=Path(cfg['namespace']);assert re.fullmatch(r'ep32-source-plan-[a-z0-9-]+',str(namespace))
state_path=namespace/'prepare-state.json'
state=json.loads(state_path.read_text()) if state_path.is_file() else {}
receipts=[]
for p in sorted(namespace.glob('bs*-attempt*-execution.json')):
 r=json.loads(p.read_text());receipts.append(dict(file=p.name,status=r.get('status'),stage=r.get('stage'),cleanup=r.get('cleanup'),results=r.get('results')))
remote='''import json,sys
from pathlib import Path
r=Path(sys.argv[1]); stage=r/'last-stage'
result=dict(last_stage=stage.read_text().strip() if stage.is_file() else None)
errors=[]
for name in ('setup.log','runtime-build.log','clock-build.log','operator-build.log'):
 p=r/name
 if p.is_file():
  lines=p.read_text(errors='replace').splitlines()
  selected=[line[:450] for line in lines if 'error:' in line or 'Error ' in line or 'failed' in line.lower()]
  if selected:errors.append(dict(file=name,lines=selected[:3]))
result['build_errors']=errors[:3]
active=r/'active-case.json'
if active.is_file():
 a=json.loads(active.read_text());o=Path(a['output']);dirs=list(o.glob('rank*'))
 counts=[sum(1 for _ in (d/'rounds.jsonl').open()) if (d/'rounds.jsonl').is_file() else 0 for d in dirs]
 result['case']=dict(output=str(o),rank_directories=len(dirs),rounds_min=min(counts,default=0),rounds_max=max(counts,default=0),host_result=(o/'host-result.json').is_file())
 log=r/('bs'+str(a['bs'])+'-full'+('-attempt'+str(sys.argv[2]) if int(sys.argv[2])>1 else '')+'-controller.log')
 if log.is_file():result['controller_tail']=log.read_text(errors='replace').splitlines()[-7:]
 worker_errors=[]
 for d in sorted(dirs):
  p=d/'worker.log'
  if p.is_file():
   lines=[line[:450] for line in p.read_text(errors='replace').splitlines() if '[error]' in line or 'Error' in line or 'failed' in line.lower()]
   if lines:worker_errors.append(dict(rank=d.name,lines=lines[:2]))
 result['worker_errors']=worker_errors[:3]
print(json.dumps(result))
'''
def check(item):
 host,entry=item
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 - '+entry['root']+' '+str(cfg.get('attempt',1))],input=remote.encode(),capture_output=True,timeout=35)
 return dict(host=host,exit=p.returncode,evidence=json.loads(p.stdout) if p.returncode==0 else dict(error='Scoped SSH read failed'))
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool: hosts=list(pool.map(check,state.get('hosts',{}).items()))
matrix=namespace/'sizes-matrix-state.json'
report=dict(matrix=json.loads(matrix.read_text()) if matrix.is_file() else None,revision=state.get('revision'),status=state.get('status'),stage=state.get('stage'),build_results=state.get('results'),receipts=receipts,hosts=hosts)
(namespace/'last-status.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
payload=json.dumps(report,separators=(',',':'))
if len(payload.encode('utf-8'))>6500:
 for r in report['receipts']:
  r.pop('results',None)
 report.pop('build_results',None)
 payload=json.dumps(report,separators=(',',':'))
assert len(payload.encode('utf-8'))<=10000,'Read saved status locally; bounded summary exceeded'
print(payload)
