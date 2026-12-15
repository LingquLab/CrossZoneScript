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
states,ready=controller.wait_idle(600,15,report/'diagnostic-idle.json',30)
if not ready:
 print(json.dumps(dict(stage='DIAGNOSTIC_WAITING_FOR_IDLE',nodes=states)),flush=True)
 raise SystemExit(0)
def control(node):
 command='python3 -c '+shlex.quote('import sys;sys.path.insert(0,'+repr(recipe)+');exec(compile(sys.stdin.read(),"<preload-diag>","exec"))')+' --node '+str(node)+' --baseline'
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],input=source,capture_output=True,text=True,timeout=690)
 (report/('node'+str(node)+'-old-control.log')).write_text(result.stdout+'\\n'+result.stderr)
 rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
 assert result.returncode==0 and len(rows)==1 and rows[0]['stage']=='OLD_SENTINEL_SAME_CHECKER_CONTROL','CONTROL_EXECUTION_FAILED'
 return rows[0]
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(control,(65,66,67,68)))
print(json.dumps(dict(stage='OLD_SENTINEL_CONTROL_RESULTS',nodes=rows,all_pass=all(row.get('status')=='PASS' for row in rows))),flush=True)
'''
    result = sp.run([*base(), 'python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())')],
                    input=remote, capture_output=True, text=True, timeout=1500)
    (OUTPUT / 'failure-diagnostic-01.log').write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows:
        print(json.dumps(row, separators=(',', ':')), flush=True)
    if result.returncode:
        import sys
        print('PRELOAD_DIAGNOSTIC_FAILED', result.stderr[-1200:], file=sys.stderr)
    return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())
