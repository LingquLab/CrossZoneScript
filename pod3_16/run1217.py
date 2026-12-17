"""Deploy pod3 launchers, then performance and profiling as separate foreground phases."""
import argparse
import json
from pathlib import Path,PurePosixPath
import shlex
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'pod2_32'))
import abba_pushonly as abba
import tilexr1216_ep16 as driver
sys.path.insert(0,str(HERE))
import collect1217
from preload_build import OPTS

OUTPUT=Path('D:/1-code/261209_mega/profiling/1217_pod3_pushonly_abba_ep16')
SUBDIR='pod3abba1217/ep16/recipe'
REMOTE=PurePosixPath('/home/cyj/combine32-compare')/SUBDIR


def status(phase):
    program='import json,pathlib\np=pathlib.Path('+repr(str(REMOTE.parent/'reports'/phase))+')\n'
    program+='''def read(name,default):
 f=p/name
 return json.loads(f.read_text()) if f.is_file() else default
s=read('controller-state.json',{});pid=s.get('pid');proc=pathlib.Path('/proc')/str(pid)/'cmdline'
running=isinstance(pid,int) and proc.is_file() and b'/pod3abba1217/ep16/recipe/controller1217.py' in proc.read_bytes()
idle=read('idle.json',{})
print(json.dumps(dict(stage='POD3_ABBA_SAVED_STATUS',phase=p.name,completed=read('progress.json',[]),
 nodes=read('nodes.json',None),controller_state=s,controller_running=running,
 last_idle_check={key:idle[key] for key in ('checked_at','ready','candidate_nodes') if key in idle},
 occupancy=[dict(node=row['node'],exit_code=row['exit_code'],idle=list(row.get('occupancy',{}).values()).count('idle'))
 for row in idle.get('nodes',[])])),flush=True)
'''
    code,rows=driver.relay('python3 -c '+shlex.quote(program),timeout=45,label=phase+'-status')
    assert code==0 and len(rows)==1
    return rows[0]


def prepare():
    files={name:(HERE/name).read_text() for name in ('node_test1217.py','preflight_check1217.py','controller1217.py')}
    program='import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp\n'
    program+='files='+repr(files)+'\nopts='+repr(OPTS)+'\nrecipe=pathlib.Path('+repr(str(REMOTE))+')\n'
    program+='''root=pathlib.Path('/home/cyj/combine32-compare')
receipt=json.loads((root/'pod3-migration1217/complete.json').read_text())
assert len(receipt['nodes'])==8 and all(row['exit_code']==0 for row in receipt['nodes'])
recipe.mkdir(parents=True,exist_ok=True)
for name,text in files.items():
 target=recipe/name
 assert not target.exists() or target.read_text()==text,'EXISTING_POD3_SCRIPT_DIFFERS'
 target.write_text(text)
source='import pathlib\\nrecipe=pathlib.Path('+repr(str(recipe))+')\\nfiles='+repr(files)+'\\nrecipe.mkdir(parents=True,exist_ok=True)\\n'
source+='for name,text in files.items():\\n target=recipe/name\\n assert not target.exists() or target.read_text()==text\\n target.write_text(text)\\n'
def one(node):
 deploy=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
  input=source,capture_output=True,text=True,timeout=40)
 assert deploy.returncode==0,'POD3_RECIPE_DEPLOY_FAILED_'+str(node)
 command=shlex.join(['python3',str(recipe/'node_test1217.py'),'--node',str(node),'--prepare'])
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],stdin=sp.DEVNULL,capture_output=True,text=True,timeout=60)
 (recipe/('setup-node'+str(node)+'.log')).write_text(r.stdout+'\\n'+r.stderr)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 return dict(node=node,exit_code=r.returncode,evidence=rows[-1:] if len(rows)==1 else [])
with cf.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,range(57,65)))
saved=dict(stage='POD3_EIGHT_NODE_ABBA_RECIPE_READY',nodes=rows,new_npu_tests=0)
(recipe/'setup-complete.json').write_text(json.dumps(saved,indent=2))
print(json.dumps(saved,separators=(',',':')),flush=True)
assert all(row['exit_code']==0 and len(row['evidence'])==1 and row['evidence'][0]['stage']=='POD3_ABBA_NODE_READY'
 for row in rows),'POD3_RECIPE_PREPARATION_FAILED'
'''
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,
                          timeout=140,label='recipe-prepare')
    (OUTPUT/'setup-receipt.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    assert code==0 and len(rows)==1


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path)
    args=parser.parse_args();params=json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(params)<={'phase','subject'}
    phase=params.get('phase','perf');assert phase in ('prepare','perf','profile','pipeline','status')
    OUTPUT.mkdir(parents=True,exist_ok=True);driver.OUTPUT=OUTPUT
    abba.OUTPUT,abba.SUBDIR,abba.REMOTE,abba.collect=OUTPUT,SUBDIR,REMOTE,collect1217
    if phase=='prepare':prepare();return 0
    if phase=='status':status(params.get('subject','perf'));return 0
    if phase=='pipeline':
        if not (OUTPUT/'setup-receipt.json').is_file():prepare()
        setup=json.loads((OUTPUT/'setup-receipt.json').read_text(encoding='utf-8'))
        assert len(setup)==1 and len(setup[0]['nodes'])==8 and all(row['exit_code']==0 for row in setup[0]['nodes'])
        for subject in ('perf','profile'):assert not status(subject)['controller_running'],'POD3_CONTROLLER_ALREADY_RUNNING'
        code,_=driver.relay(shlex.join(['python3',str(REMOTE/'controller1217.py'),'--phase','pipeline']),
                            timeout=4300,label='pipeline-run')
        saved={subject:status(subject) for subject in ('perf','profile')}
        # Preserve/export a completed performance phase even if profiling is blocked.
        for subject in ('perf','profile'):
            if saved[subject]['completed']:abba.export(saved[subject],subject)
        return code
    setup=json.loads((OUTPUT/'setup-receipt.json').read_text(encoding='utf-8'))
    assert len(setup)==1 and len(setup[0]['nodes'])==8 and all(row['exit_code']==0 for row in setup[0]['nodes'])
    saved=status(phase);assert not saved['controller_running'],'POD3_CONTROLLER_ALREADY_RUNNING'
    if not saved['completed']:
        code,_=driver.relay(shlex.join(['python3',str(REMOTE/'controller1217.py'),'--phase',phase]),
                            timeout=4200,label=phase+'-run')
        saved=status(phase)
        if code:return code
    abba.export(saved,phase)
    if phase=='perf':
        program='import json,pathlib\np=pathlib.Path('+repr(str(REMOTE.parent/'reports/perf/performance-exported.json'))+')\n'
        program+='p.write_text(json.dumps({"exported":True,"native_revision":"'+abba.PIN+'"}))\nprint(json.dumps({"stage":"POD3_PERFORMANCE_EXPORTED"}))\n'
        code,rows=driver.relay('python3 -c '+shlex.quote(program),timeout=30,label='perf-exported')
        assert code==0 and len(rows)==1
    return 0


if __name__=='__main__':raise SystemExit(main())
