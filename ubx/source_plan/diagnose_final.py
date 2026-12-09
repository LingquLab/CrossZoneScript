"""Read final worker exits, verification fields and queue diagnostics for the saved BS32 attempt."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
n=Path(cfg['namespace']);assert re.fullmatch(r'ep32-source-plan-[a-z0-9-]+',str(n))
s=json.loads((n/'prepare-state.json').read_text())
remote='''import collections,json,sys
from pathlib import Path
r=Path(sys.argv[1]);a=json.loads((r/'active-case.json').read_text());o=Path(a['output']);result=[];tails=[]
for d in sorted(o.glob('rank*'),key=lambda p:int(p.name[4:])):
 p=d/'rounds.jsonl';rows=[json.loads(line) for line in p.read_text().splitlines()] if p.is_file() else []
 log=d/'worker.log';lines=log.read_text(errors='replace').splitlines() if log.is_file() else []
 negative=collections.Counter()
 for row in rows:
  for key,value in row.items():
   if value is False:negative[key]+=1
 entry=dict(rank=int(d.name[4:]),rounds=len(rows),false_fields=dict(negative),last_line=lines[-1][:400] if lines else '')
 if rows:entry['last_fields']={k:rows[-1][k] for k in ('verified','output_verified','route_sync_verified','source_plan_verified','count_verified','status','source_plan_qps','source_plan_frame_bytes') if k in rows[-1]}
 result.append(entry)
 if len(tails)<2:tails.append(dict(rank=entry['rank'],tail=[line[:400] for line in lines[-7:]]))
print(json.dumps(dict(ranks=result,tails=tails),separators=(',',':')))
'''
def read(item):
 host,entry=item
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 - '+entry['root']],input=remote.encode(),capture_output=True,timeout=45)
 (n/(host+'-final-diagnostic.stdout')).write_bytes(p.stdout);(n/(host+'-final-diagnostic.stderr')).write_bytes(p.stderr)
 assert p.returncode==0,'Scoped diagnostic failed'
 full=json.loads(p.stdout)
 groups={}
 for row in full['ranks']:
  key=json.dumps({k:v for k,v in row.items() if k not in ('rank',)},sort_keys=True)
  groups.setdefault(key,[]).append(row['rank'])
 return dict(host=host,groups=[dict(ranks=ids,evidence=json.loads(key)) for key,ids in groups.items()],tails=full['tails'])
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:report=list(pool.map(read,s['hosts'].items()))
(n/'final-diagnostic.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
output=json.dumps(report,separators=(',',':'));assert len(output.encode())<12000
print(output)
