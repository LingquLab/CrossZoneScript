"""Read exact R7 artifacts and require no prior task workers before another test."""
import argparse,json,shlex
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from control import Control,HOSTS,RUNC
COMMIT='64968df49582cbf2941121a5660bd6f46627250a'

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 assert json.loads(p.parse_args().args_file.read_text())=={}
 control=Control()
 prior=json.loads((Path.cwd()/'rb-r7-control/candidate-result.json').read_text())
 assert prior['status']=='FAIL' and prior['all_64_idle_at_launch'] and prior['launched']
 guest=r'''
import json,re
from collections import Counter
from pathlib import Path
r=Path('/tmp/pr3-recvbench-20261217-ep64-r7');run=r/'run-candidate-balanced-01'
receipt=json.loads((run/'node-result.json').read_text());assert receipt['exit']!=0
owned=[]
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:a=(p/'cmdline').read_bytes().split(bytes([0]))
 except OSError:continue
 if any(x.decode(errors='replace') in (str(r/'recvbench-r7-worker.py'),str(r/'recvbench-r7-node.py')) for x in a):owned.append(int(p.name))
assert not owned,('Prior task still active',owned)
lines=(run/'torchrun.stdout').read_text(errors='replace').splitlines()
exceptions=[]
for line in lines:
 if 'MegaMoE recv readiness:' in line or ('MegaMoE recv state:' in line and 'block=6 ' not in line):exceptions.append(line[-900:])
print(json.dumps(dict(status='PASS',node_exit=receipt['exit'],owned=owned,exceptions=exceptions[:4],trace_count=len(list(run.glob('rank*/timer-trace-*/*_timer.json'))),npu_workload_replayed=False)))
'''
 with ThreadPoolExecutor(max_workers=8) as pool:
  rows=list(pool.map(lambda host:control.call(host,RUNC+shlex.quote(guest),label='previous-r7-receipt',timeout=70),HOSTS))
 assert all(row.get('ssh_exit')==0 and row.get('result') and row['result']['status']=='PASS' and not row['result']['owned'] for row in rows)
 result=dict(status='PASS',commit=COMMIT,scope='Saved R7 failure and exact task process identity only; no replay',hosts=rows,npu_workload_started=False)
 (control.directory/'previous-r7-receipts.json').write_text(json.dumps(result,indent=2))
 print(json.dumps(result))
if __name__=='__main__':main()
