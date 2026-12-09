"""Read only the first preserved MR registration errors and their caller labels from the failed baseline."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
candidate=cfg['candidate'];assert re.fullmatch('[0-9a-f]{40}',candidate)
preparation=json.loads((Path('ep32-planning-'+candidate[:7])/'prepare-state.json').read_text())
baseline=preparation['builds'][0]
assert baseline['revision']=='1107ece6670fb233f4dd70d35f018560d2ffb428'
remote=r'''import collections,json,sys
from pathlib import Path
root=Path(sys.argv[1]);out=root/'results-bs32-full'
rows=[];ends=collections.Counter()
for directory in sorted(out.glob('rank*'),key=lambda p:int(p.name[4:])):
 p=directory/'worker.log'
 if not p.is_file(): continue
 lines=p.read_text(errors='replace').splitlines()
 selected=[i for i,line in enumerate(lines) if 'RDMA MR registration failed errno=' in line]
 last=lines[-1] if lines else ''
 if last: ends[last[:160]]+=1
 if selected:
  start=selected[0]
  rows.append({'rank':int(directory.name[4:]),'first_error':lines[start][:240],
               'following':lines[start+1:start+4],'final_line':last[:240]})
print(json.dumps({'mr_failure_count':len(rows),'examples':rows[:4],
 'final_line_counts':[{'line':line,'count':n} for line,n in ends.items()][:8]},separators=(',',':')))
'''
def check(item):
 host,entry=item
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 - '+entry['root']],input=remote.encode(),capture_output=True,timeout=30)
 assert p.returncode==0,'Read-only MR error query failed'
 return dict(host=host,evidence=json.loads(p.stdout))
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 rows=list(pool.map(check,baseline['hosts'].items()))
output=json.dumps(dict(baseline=baseline['revision'],hosts=rows),separators=(',',':'))
assert len(output.encode())<6000
print(output)
