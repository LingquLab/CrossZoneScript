"""Archive the confirmed interrupted profiling attempt, then retry that phase."""
import json
from pathlib import Path
import shlex

import abba_pushonly as abba
from abba_pushonly_common import PIN
import tilexr1216_ep16 as driver
from preload_build import OPTS

CASE='sentinel-16p-bs256-pushonlyabba1217-tokenmajor-profile-mte'


def main():
    driver.OUTPUT=abba.OUTPUT
    perf=json.loads((abba.OUTPUT/'perf-summary.json').read_text(encoding='utf-8'))
    assert perf['stage']=='ABBA_PERFORMANCE_COMPLETE' and perf['native_revision']==PIN
    saved=abba.progress('profile')
    assert not saved['controller_running']
    if saved['completed']:
        abba.export(saved,'profile')
        return 0
    assert saved['nodes']==perf['nodes']==[65,66]
    assert saved['controller_state']['status']=='EXITED' and saved['controller_state']['exit_code']==1
    files={name:Path(__file__).with_name(name).read_text() for name in
           ('node_abba_profile_preserve1217.py','abba_profile_recovered_controller.py')}
    program='import concurrent.futures as cf,fcntl,json,pathlib,shlex,subprocess as sp\n'
    program+='recipe=pathlib.Path('+repr(str(abba.REMOTE))+')\nfiles='+repr(files)+'\nopts='+repr(OPTS)+'\ncase='+repr(CASE)+'\npin='+repr(PIN)+'\n'
    program+='''for name,text in files.items():
 p=recipe/name
 assert not p.exists() or p.read_text()==text
 p.write_text(text)
report=recipe.parent/'reports/profile'
with (report/'controller.lock').open('a') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 progress=json.loads((report/'progress.json').read_text()) if (report/'progress.json').exists() else []
 assert not progress
 receipt=report/(case+'-results.json')
 backup=receipt.with_name(case+'-results.interrupted-bridge-iteration02.json')
 old=json.loads((receipt if receipt.exists() else backup).read_text())
 assert len(old)==2 and {row['node'] for row in old}=={65,66}
 assert all(row['status']=='FAIL' and row['exit_code']==1 and row['revision']==pin for row in old)
 source=files['node_abba_profile_preserve1217.py']
 def one(node):
  command='python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')+' --node-rank '+str(node-65)
  r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],input=source,capture_output=True,text=True,timeout=50)
  rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
  return dict(node=node,exit_code=r.returncode,evidence=rows)
 with cf.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,(65,66)))
 print(json.dumps(dict(stage='ABBA_PROFILE_INTERRUPTION_PRESERVED',nodes=rows)),flush=True)
 assert all(row['exit_code']==0 and len(row['evidence'])==1 for row in rows),'PRESERVING_PROFILE_FAILED'
 if receipt.exists():
  assert not backup.exists()
  receipt.rename(backup)
 for name in ('controller-state.json',case+'-node65.log',case+'-node66.log'):
  p=report/name;q=p.with_name(p.name+'.interrupted-bridge-iteration02')
  if p.exists() and not q.exists():q.write_bytes(p.read_bytes())
'''
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,
                            timeout=90,label='profile-preserve-sigterm')
    assert code==0 and len(rows)==1
    code,_=driver.relay('python3 '+str(abba.REMOTE/'abba_profile_recovered_controller.py'),
                        timeout=3400,label='profile-recovered-run')
    saved=abba.progress('profile')
    if code:
        print(json.dumps(dict(stage='ABBA_RECOVERED_PROFILE_INCOMPLETE',exit_code=code,
                             completed_cases=len(saved['completed']),nodes=saved['nodes'])),flush=True)
        return code
    abba.export(saved,'profile')
    return 0


if __name__=='__main__':
    raise SystemExit(main())
