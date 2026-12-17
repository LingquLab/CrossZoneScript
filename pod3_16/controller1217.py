"""Select two idle pod3 nodes; run a single phase with durable no-replay receipts."""
import argparse
import concurrent.futures as cf
import datetime
import fcntl
import json
import os
from pathlib import Path
import shlex
import subprocess as sp
import time

ROOT=Path('/home/cyj/combine32-compare')
RECIPE=ROOT/'pod3abba1217/ep16/recipe'
PIN='0d169414b9e080b3e9e487da66ee4caf33557dc7'
OPTS=['-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','UpdateHostKeys=no','-o','ForwardAgent=no','-o','ConnectTimeout=8']


def stamp():return datetime.datetime.now(datetime.timezone.utc).isoformat()


def remote(node,arguments,timeout=100):
    assert node in range(57,65)
    command=shlex.join(['python3',str(RECIPE/'node_test1217.py'),'--node',str(node),*arguments])
    r=sp.run(['ssh',*OPTS,'root@7.248.102.'+str(node),command],stdin=sp.DEVNULL,capture_output=True,text=True,timeout=timeout)
    rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
    return r,rows


def idle_snapshot():
    def one(node):
        try:
            r,rows=remote(node,['--idle'],90)
            return dict(node=node,exit_code=r.returncode,**(rows[0] if len(rows)==1 else {})) if len(rows)!=1 else dict(rows[0],exit_code=r.returncode)
        except (OSError,sp.TimeoutExpired):return dict(node=node,exit_code=124)
    with cf.ThreadPoolExecutor(max_workers=8) as pool:return list(pool.map(one,range(57,65)))


def wait_pair(report,selected):
    deadline=time.monotonic()+1200
    pair=None;since=None
    while True:
        rows=idle_snapshot()
        free=sorted(row['node'] for row in rows if row['exit_code']==0 and len(row.get('occupancy',{}))==8
                    and set(row['occupancy'].values())=={'idle'})
        candidate=(selected if selected and set(selected)<=set(free) else None) if selected else (free[:2] if len(free)>=2 else None)
        now=time.monotonic()
        if candidate!=pair or candidate is None:since=now if candidate else None
        pair=candidate
        ready=since is not None and now-since>=15
        (report/'idle.json').write_text(json.dumps(dict(checked_at=stamp(),nodes=rows,candidate_nodes=pair,ready=ready,
            stable_seconds=round(now-since) if since is not None else 0),indent=2))
        if ready:return pair
        if now>=deadline:
            print(json.dumps(dict(stage='POD3_WAITING_FOR_IDLE',selected_nodes=selected,
                occupancy=[dict(node=row['node'],exit_code=row['exit_code'],idle=list(row.get('occupancy',{}).values()).count('idle')) for row in rows])),flush=True)
            return None
        time.sleep(min(5,max(0,deadline-time.monotonic())))


def execute(phase):
    report=ROOT/'pod3abba1217/ep16/reports'/phase
    report.mkdir(parents=True,exist_ok=True)
    with (report/'controller.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps(dict(stage='POD3_CONTROLLER_ALREADY_RUNNING',phase=phase)),flush=True);return 3
        state=report/'controller-state.json'
        state.write_text(json.dumps(dict(pid=os.getpid(),status='RUNNING',started=stamp(),phase=phase)))
        code=1
        try:
            code=run_case(report,phase)
            return code
        finally:state.write_text(json.dumps(dict(pid=os.getpid(),status='EXITED',exit_code=code,finished=stamp(),phase=phase)))


def run_case(report,phase):
    case='sentinel-16p-bs256-pod3abba1217-tokenmajor-'+phase+'-mte'
    configuration=dict(case=case,variant='tokenmajor',phase=phase,repeat=1,bs=256,backend='mte',
        port=63721 if phase=='perf' else 63722,domain=2721 if phase=='perf' else 2722)
    start=dict(revisions={'tokenmajor':PIN},world_size=16,cases=[configuration])
    path=report/'start.json'
    if path.exists():assert json.loads(path.read_text())==start,'POD3_RECIPE_CHANGED'
    else:path.write_text(json.dumps(start,indent=2))
    completed=report/'complete.json'
    if completed.exists():
        saved=json.loads(completed.read_text());assert len(saved)==1 and saved[0]['case']==case and saved[0]['revision']==PIN
        print(json.dumps(dict(stage='POD3_PHASE_ALREADY_COMPLETE',phase=phase,completed=saved)),flush=True);return 0
    receipt=report/(case+'-results.json')
    assert not receipt.exists(),'POD3_PREVIOUS_FAILED_CASE_REQUIRES_INSPECTION'
    selection=report/'nodes.json'
    selected=json.loads(selection.read_text()) if selection.exists() else None
    if phase=='profile':
        perf=report.parent/'perf'
        passed=json.loads((perf/'complete.json').read_text())
        assert len(passed)==1 and passed[0]['revision']==PIN and passed[0]['ranks']==16
        assert (perf/'performance-exported.json').is_file(),'EXPORT_PERFORMANCE_BEFORE_PROFILING'
        nodes=json.loads((perf/'nodes.json').read_text())
        assert selected is None or selected==nodes
        selected=nodes
    nodes=wait_pair(report,selected)
    if nodes is None:return 3
    assert len(nodes)==2 and all(node in range(57,65) for node in nodes)
    selection.write_text(json.dumps(nodes))
    print(json.dumps(dict(stage='POD3_EP16_NODES_SELECTED',nodes=nodes,phase=phase)),flush=True)
    preflight=report.parent/'device-preflight.json'
    if preflight.exists():
        saved=json.loads(preflight.read_text())
        assert sorted(row['node'] for row in saved)==nodes and all(row['status']=='PASS' for row in saved),'POD3_PREFLIGHT_FAILED_OR_PAIR_CHANGED'
    else:
        def check(node):
            r,rows=remote(node,['--preflight'],260)
            (report/f'preflight-node{node}.log').write_text(r.stdout+'\n'+r.stderr)
            assert len(rows)==1,'INVALID_POD3_PREFLIGHT_RECEIPT'
            return dict(rows[0],process_exit=r.returncode)
        with cf.ThreadPoolExecutor(max_workers=2) as pool:saved=list(pool.map(check,nodes))
        preflight.write_text(json.dumps(saved,indent=2))
        print(json.dumps(dict(stage='POD3_EP16_PREFLIGHT',nodes=saved)),flush=True)
        assert all(row['status']=='PASS' and row['process_exit']==row['exit_code']==0 for row in saved)
    if wait_pair(report,nodes) is None:return 3
    def one(node):
        config=dict(configuration,nodes=nodes,rank=nodes.index(node),master='7.248.102.'+str(nodes[0]))
        r,rows=remote(node,['--config-json',json.dumps(config)],1240)
        (report/(case+f'-node{node}.log')).write_text(r.stdout+'\n'+r.stderr)
        assert len(rows)==1,'INVALID_POD3_NODE_RECEIPT'
        return dict(rows[0],node=node,process_exit=r.returncode)
    with cf.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,nodes))
    receipt.write_text(json.dumps(rows,indent=2))
    print(json.dumps(dict(stage='POD3_EP16_CASE_RESULT',case=case,nodes=rows)),flush=True)
    if not all(row['status']=='PASS' and row['process_exit']==row['exit_code']==0 and row['revision']==PIN for row in rows):return 1
    summary=dict(configuration,nodes=nodes,ranks=sum(row['ranks'] for row in rows),
        traces=sum(row['phase_traces'] for row in rows),revision=PIN,output_checked=False)
    assert summary['ranks']==16 and summary['traces']==(64 if phase=='profile' else 0)
    (report/'progress.json').write_text(json.dumps([summary],indent=2))
    completed.write_text(json.dumps([summary],indent=2))
    print(json.dumps(dict(stage='POD3_EP16_PHASE_COMPLETE',phase=phase,completed=[summary])),flush=True)
    return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--phase',choices=('perf','profile'),required=True)
    args=parser.parse_args()
    try:raise SystemExit(execute(args.phase))
    except Exception as error:
        print(json.dumps(dict(stage='POD3_CONTROLLER_ERROR',phase=args.phase,error=type(error).__name__,detail=str(error)[:250])),flush=True)
        raise SystemExit(1)
