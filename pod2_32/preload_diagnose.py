"""Preserve the failed candidate and distinguish a preload failure from a cold-run checker failure."""
import json
from pathlib import Path
import shlex
import subprocess as sp

from preload_build import OUTPUT, REMOTE, OPTS, base


def main():
    source = Path(__file__).with_name('node_preload_diagnose.py').read_text(encoding='utf-8')
    remote = 'import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp,sys\n'
    remote += 'source=' + repr(source) + '\nrecipe=' + repr(str(REMOTE)) + '\nopts=' + repr(OPTS) + '\n'
    remote += '''sys.path.insert(0,recipe)
import controller
report=pathlib.Path('/home/cyj/combine32-compare/routepreload1215/reports/run01')
def collect(node):
 command='python3 -c '+shlex.quote('import sys;sys.path.insert(0,'+repr(recipe)+');exec(compile(sys.stdin.read(),"<preload-diag>","exec"))')+' --node '+str(node)
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],input=source,capture_output=True,text=True,timeout=90)
 (report/('node'+str(node)+'-failure-evidence.log')).write_text(result.stdout+'\\n'+result.stderr)
 rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
 assert result.returncode==0 and len(rows)==1,'NODE_DIAGNOSTIC_FAILED'
 return rows[0]
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(collect,(65,66,67,68)))
print(json.dumps(dict(stage='PRELOAD_FAILURE_COLLECTED',nodes=rows)),flush=True)
assert all(row['temporary_mounts']==0 for row in rows),'TASK_MOUNT_REMAINS'
def control(node,kind):
 command='python3 -c '+shlex.quote('import sys;sys.path.insert(0,'+repr(recipe)+');exec(compile(sys.stdin.read(),"<preload-diag>","exec"))')+' --node '+str(node)+' --'+kind
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],input=source,capture_output=True,text=True,timeout=690)
 (report/('node'+str(node)+'-'+kind+'-control.log')).write_text(result.stdout+'\\n'+result.stderr)
 rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
 assert result.returncode==0 and len(rows)==1 and rows[0]['stage']=='PRELOAD_DIAGNOSTIC_CASE','CONTROL_EXECUTION_FAILED_'+str(node)+'_'+result.stdout[-400:]
 return rows[0]
for kind in ('baseline','candidate'):
 states,ready=controller.wait_idle(1800,15,report/'diagnostic-idle.json',30)
 if not ready:
  print(json.dumps(dict(stage='DIAGNOSTIC_WAITING_FOR_IDLE',next_case=kind,nodes=states)),flush=True)
  raise SystemExit(0)
 with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(lambda node:control(node,kind),(65,66,67,68)))
 print(json.dumps(dict(stage='PRELOAD_DIAGNOSTIC_RESULTS',kind=kind,nodes=rows,all_pass=all(row.get('status')=='PASS' for row in rows))),flush=True)
'''
    result = sp.run([*base(), 'python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())')],
                    input=remote, capture_output=True, text=True, timeout=5300)
    for attempt in range(1,100):
        log = OUTPUT / f'failure-diagnostic-{attempt:02d}.log'
        if not log.exists():
            log.write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
            break
    else:
        raise RuntimeError('DIAGNOSTIC_LOG_LIMIT')
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows:
        print(json.dumps(row, separators=(',', ':')), flush=True)
    if result.returncode:
        import sys
        print('PRELOAD_DIAGNOSTIC_FAILED', result.stderr[-1200:], file=sys.stderr)
    return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())
