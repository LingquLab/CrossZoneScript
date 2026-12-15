"""四机仅续跑 BS256 MTE 的四个随机置换用例。"""
import concurrent.futures
import datetime
import json
from pathlib import Path
import shlex
import sys

import controller
from route_permutation import balanced_routes,shuffled_routes

ROOT=Path('/home/cyj/combine32-compare')
RECIPE=ROOT/'randomshift1215/recipe'
REPORT=ROOT/'randomshift1215/reports/run01'
FILES=('node_random.py','node_case.py','make_bench.py','route_permutation.py','controller.py','random_controller.py')


def main(batches=(256,),run_name="randomshift1215"):
    global RECIPE,REPORT
    assert run_name in ("randomshift1215","randomshift1215large")
    RECIPE=ROOT/run_name/"recipe"
    REPORT=ROOT/run_name/"reports/run01"
    if 1024 in batches and (ROOT/run_name/'BS1024.PAUSED').exists():
        print(json.dumps(dict(stage='BS1024_PAUSED_BY_USER')),flush=True)
        return 4
    routing={str(bs):shuffled_routes(balanced_routes(bs))[1]["routes_sha256"] for bs in batches}
    REPORT.mkdir(parents=True,exist_ok=True)
    start=REPORT/'start.json'
    if start.exists():
        saved=json.loads(start.read_text())['routes_sha256']
        assert saved==routing or (tuple(batches)==(256,) and saved==routing['256'])
    else:start.write_text(json.dumps(dict(started=datetime.datetime.now(datetime.timezone.utc).isoformat(),routes_sha256=routing)))
    extract="import pathlib,sys,tarfile,shutil; root=pathlib.Path('__RECIPE__'); root.mkdir(parents=True,exist_ok=True)\nwith tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as tar:\n for member in tar:\n  assert member.isfile() and member.name in "+repr(FILES)+"\n  with tar.extractfile(member) as source,(root/member.name).open('wb') as dest:shutil.copyfileobj(source,dest)\n"
    extract=extract.replace('__RECIPE__',str(RECIPE))
    suffix=' --recipe-name '+run_name+' --batches '+' '.join(map(str,batches))
    def setup(node):
        code,out,err=controller.remote(node,'python3 -c '+shlex.quote(extract)+' && python3 '+str(RECIPE/'node_random.py')+' --setup'+suffix,
            input_file=RECIPE/'bundle.tar',timeout=90)
        (REPORT/f'node{node}-setup.log').write_text(out+'\n'+err)
        rows=[json.loads(line) for line in out.splitlines() if line.startswith('{')]
        assert code==0 and len(rows)==1 and rows[0]['routes_sha256']==routing,'NODE_RANDOM_SETUP_FAILED'
        return dict(exit_code=code,**rows[0])
    prepared=controller.collect_parallel(setup)
    print(json.dumps(dict(stage='RANDOM_SETUP',nodes=prepared)),flush=True)
    assert all(row['exit_code']==0 for row in prepared)
    progress=REPORT/'progress.json'
    completed=json.loads(progress.read_text()) if progress.exists() else []
    assert len({row['case'] for row in completed})==len(completed)
    results=[]
    configurations=[(bs,variant,phase) for bs in batches for variant in ("original","sentinel") for phase in ("perf","profile")]
    for sequence,(bs,variant,phase) in enumerate(configurations,1):
        prefix="pr3" if variant=="original" else "sentinel"
        case=f'{prefix}-32p-bs{bs}-{run_name}-{phase}-mte'
        base=dict(case=case,variant=variant,backend='mte',bs=bs,phase=phase,port=61360+sequence,domain=720+sequence)
        cached=next((row for row in completed if row['case']==case),None)
        if cached:
            def verify(node):
                config=dict(base,rank=node-65)
                code,out,err=controller.remote(node,'python3 '+str(RECIPE/'node_random.py')+' --verify-json '+shlex.quote(json.dumps(config))+' --recipe-name '+run_name,timeout=45)
                (REPORT/(case+f'-node{node}-verify.log')).write_text(out+'\n'+err)
                return dict(exit_code=code)
            checks=controller.collect_parallel(verify)
            assert all(row['exit_code']==0 for row in checks),'CACHED_RANDOM_RESULT_INVALID'
            results.append(cached)
            print(json.dumps(dict(cached,reused=True)),flush=True)
            continue
        states,ready=controller.wait_idle(3600,15,REPORT/'idle-monitor.json',30)
        if bs==1024 and (ROOT/run_name/'BS1024.PAUSED').exists():
            print(json.dumps(dict(stage='BS1024_PAUSED_BY_USER')),flush=True)
            return 4
        (REPORT/(case+'-idle.json')).write_text(json.dumps(states,indent=2))
        if not ready:
            print(json.dumps(dict(stage='WAITING_FOR_IDLE',case=case,nodes=states)),flush=True)
            return 3
        def launch(node):
            config=dict(base,rank=node-65)
            code,out,err=controller.remote(node,'python3 '+str(RECIPE/'node_random.py')+' --config-json '+shlex.quote(json.dumps(config))+' --recipe-name '+run_name)
            (REPORT/(case+f'-node{node}.log')).write_text(out+'\n'+err)
            rows=[json.loads(line) for line in out.splitlines() if line.startswith('{')]
            assert len(rows)==1,'INVALID_RANDOM_NODE_RECEIPT'
            row=rows[0]
            assert row['exit_code']==code
            return row
        rows=controller.collect_parallel(launch)
        (REPORT/(case+'-results.json')).write_text(json.dumps(rows,indent=2))
        if not all(row.get('status')=='PASS' and row['exit_code']==0 for row in rows):
            print(json.dumps(dict(stage='CASE_FAILED',case=case,nodes=rows)),flush=True)
            return 1
        assert all(row['routes_sha256']==routing[str(bs)] for row in rows)
        summary=dict(case=case,variant=variant,backend='mte',bs=bs,phase=phase,ranks=sum(row['ranks'] for row in rows),
            traces=sum(row['phase_traces'] for row in rows),routes_sha256=routing[str(bs)])
        assert summary['ranks']==32
        results.append(summary)
        temporary=progress.with_suffix('.json.part')
        temporary.write_text(json.dumps(results,indent=2));temporary.replace(progress)
        print(json.dumps(summary),flush=True)
    assert len(results)==4*len(batches)
    (REPORT/'complete.json').write_text(json.dumps(dict(cases=results,finished=datetime.datetime.now(datetime.timezone.utc).isoformat()),indent=2))
    print(json.dumps(dict(stage='RANDOM_TESTS_COMPLETE',executions=4*len(batches),profiled_ranks=64*len(batches),routes_sha256=routing)),flush=True)
    return 0


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--run-name",choices=("randomshift1215","randomshift1215large"),default="randomshift1215")
    parser.add_argument("--batches",nargs="+",type=int,choices=(256,512,1024),default=[256])
    args=parser.parse_args()
    try:raise SystemExit(main(tuple(args.batches),args.run_name))
    except Exception as error:
        print(json.dumps(dict(stage='RANDOM_CONTROLLER_ERROR',error=type(error).__name__,detail=str(error)[:250])),flush=True)
        raise SystemExit(1)
