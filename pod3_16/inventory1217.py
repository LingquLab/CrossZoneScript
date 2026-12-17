"""Pause further pod2 scheduling and inventory pod3 before copying or testing."""
import json
from pathlib import Path
import shlex
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pod2_32'))
import tilexr1216_ep16 as driver
from preload_build import OPTS

OUTPUT=Path('D:/1-code/261209_mega/profiling/1217_pod3_pushonly_abba_ep16')


def main():
    OUTPUT.mkdir(parents=True,exist_ok=True)
    driver.OUTPUT=OUTPUT
    source=Path(__file__).with_name('node_inventory1217.py').read_text()
    program='import concurrent.futures as cf,datetime,json,os,pathlib,shlex,subprocess as sp\n'
    program+='source='+repr(source)+'\nopts='+repr(OPTS)+'\n'
    program+='''root=pathlib.Path('/home/cyj/combine32-compare/pushonlyabba1217/ep16')
recipe=root/'recipe'
active=[]
for phase in ('perf','profile'):
 p=root/'reports'/phase/'controller-state.json'
 if not p.is_file():continue
 state=json.loads(p.read_text());pid=state.get('pid')
 try:argv=(pathlib.Path('/proc')/str(pid)/'cmdline').read_bytes().decode(errors='replace').split('\\0')[:-1]
 except OSError:continue
 if any(value.startswith(str(recipe)+'/') and value.endswith('.py') for value in argv):
  active.append(dict(phase=phase,pid=pid))
pause=root/'reports/pod2-paused.json'
pause.write_text(json.dumps(dict(paused=True,reason='User moved ABBA testing to pod3; do not resume pod2',
 checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),active_controllers=active),indent=2))
print(json.dumps(dict(stage='POD2_FURTHER_SCHEDULING_PAUSED',active_controllers=active,new_tests=0)),flush=True)
def one(node):
 command='python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')+' --node '+str(node)
 try:
  r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],input=source,capture_output=True,text=True,timeout=390)
  rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
  return dict(node=node,exit_code=r.returncode,evidence=rows[-1:] if len(rows)==1 else [],
   transport_stderr_bytes=len(r.stderr.encode()))
 except sp.TimeoutExpired:return dict(node=node,exit_code=124,evidence=[])
with cf.ThreadPoolExecutor(max_workers=8) as pool:
 rows=list(pool.map(one,(*range(57,65),65,66,67,68)))
receipt=pathlib.Path('/home/cyj/combine32-compare/pod3-migration1217-inventory.json')
receipt.write_text(json.dumps(dict(nodes=rows,active_pod2_controllers=active),indent=2))
print(json.dumps(dict(stage='POD3_MIGRATION_INVENTORY',nodes=rows,active_pod2_controllers=active,
 new_npu_tests=0,files_copied=0,processes_stopped=0),separators=(',',':')),flush=True)
assert not active,'POD2_CONTROLLER_REQUIRES_TARGETED_STOP'
assert all(row['exit_code']==0 and len(row['evidence'])==1 for row in rows),'POD3_INVENTORY_INCOMPLETE'
assert all(not row['evidence'][0]['task_processes'] for row in rows if row['node']>=65),'POD2_TEST_REQUIRES_TARGETED_STOP'
'''
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),
                          source=program,timeout=430,label='migration-inventory')
    (OUTPUT/'inventory-receipt.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    assert code==0 and len(rows)==2,'MIGRATION_INVENTORY_OR_POD2_PAUSE_FAILED'
    return 0


if __name__=='__main__':raise SystemExit(main())
