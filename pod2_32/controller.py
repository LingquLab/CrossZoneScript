"""跳板机协调四机测试；只在 32 张卡均空闲时启动。"""
import argparse
import concurrent.futures as cf
import datetime
import json
from pathlib import Path
import shlex
import subprocess as sp
import sys
import time

ROOT = Path('/home/cyj/combine32-compare')
OPTS = ['-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','UpdateHostKeys=no','-o','ForwardAgent=no','-o','ConnectTimeout=8']
NODES = (65, 66, 67, 68)


def remote(node, command, timeout=690, input_file=None):
    if input_file is None:
        result = sp.run(['ssh',*OPTS,'root@7.248.102.'+str(node),command],stdin=sp.DEVNULL,capture_output=True,text=True,timeout=timeout)
    else:
        with input_file.open('rb') as stream:
            result = sp.run(['ssh',*OPTS,'root@7.248.102.'+str(node),command],stdin=stream,capture_output=True,timeout=timeout)
        return result.returncode, result.stdout.decode(errors='replace'), result.stderr.decode(errors='replace')
    return result.returncode, result.stdout, result.stderr


def collect_parallel(function):
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [(node,pool.submit(function,node)) for node in NODES]
        rows = []
        for node, future in futures:
            try:
                rows.append(dict(node=node,**future.result()))
            except Exception as error:
                rows.append(dict(node=node,exit_code=1,error=type(error).__name__))
        return rows


def idle():
    def one(node):
        code,out,_ = remote(node,'python3 /home/cyj/combine32-compare/recipe/node_case.py --idle',timeout=85)
        return dict(exit_code=code,**json.loads(out)) if code==0 else dict(exit_code=code)
    rows=collect_parallel(one)
    return rows, all(row['exit_code']==0 and set(row['occupancy'].values())=={'idle'} for row in rows)


def wait_idle(timeout=120, interval=5, state_file=None, stable_seconds=0):
    deadline=time.monotonic()+timeout
    ready_since=None
    while True:
        rows,all_idle=idle()
        now=time.monotonic()
        ready_since=(now if ready_since is None else ready_since) if all_idle else None
        stable_for=0 if ready_since is None else now-ready_since
        ready=all_idle and stable_for>=stable_seconds
        if state_file is not None:
            state_file.write_text(json.dumps(dict(checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                ready=ready,all_idle=all_idle,stable_seconds=round(stable_for),
                remaining_seconds=max(0,round(deadline-now)),nodes=rows),indent=2))
        if ready or now>=deadline:
            return rows,ready
        if any(row['exit_code'] or 'unknown' in row.get('occupancy',{}).values() for row in rows):
            return rows,False
        time.sleep(min(interval,max(0,deadline-time.monotonic())))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--phase',choices=('smoke','matrix'),required=True)
    parser.add_argument('--batch',required=True)
    parser.add_argument('--resume',action='store_true')
    parser.add_argument('--idle-timeout',type=int,default=120)
    parser.add_argument('--idle-interval',type=int,default=5)
    parser.add_argument('--idle-stable',type=int,default=0)
    args=parser.parse_args()
    assert 1<=args.idle_timeout<=21600 and 1<=args.idle_interval<=60 and 0<=args.idle_stable<=120
    import re
    assert re.fullmatch('[a-z0-9.-]{1,32}',args.batch)
    report=ROOT/'reports'/args.batch
    cached=[]
    if args.resume:
        start=json.loads((report/'start.json').read_text())
        assert start['phase']==args.phase and start['batch']==args.batch
        if (report/'progress.json').exists():cached=json.loads((report/'progress.json').read_text())
        assert len({row['case'] for row in cached})==len(cached)
    else:
        assert not report.exists(),'EXISTING_BATCH_NOT_REPLAYED'
        report.mkdir(parents=True)
        (report/'start.json').write_text(json.dumps(dict(phase=args.phase,batch=args.batch,started=datetime.datetime.now(datetime.timezone.utc).isoformat())))
    extract="import pathlib,sys,tarfile,shutil; root=pathlib.Path('/home/cyj/combine32-compare/recipe'); root.mkdir(parents=True,exist_ok=True)\nwith tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as tar:\n for member in tar:\n  assert member.isfile() and member.name in ('node_case.py','make_bench.py','controller.py')\n  with tar.extractfile(member) as source,(root/member.name).open('wb') as dest: shutil.copyfileobj(source,dest)\n"
    def setup(node):
        code,out,err=remote(node,'python3 -c '+shlex.quote(extract)+' && python3 /home/cyj/combine32-compare/recipe/node_case.py --setup',input_file=ROOT/'recipe/suite.tar',timeout=60)
        (report/('node'+str(node)+'-setup.log')).write_text(out+'\n'+err)
        return dict(exit_code=code)
    setup_rows=collect_parallel(setup)
    if not all(row['exit_code']==0 for row in setup_rows):
        print(json.dumps(dict(stage='SETUP_FAILED',nodes=setup_rows)))
        return 1
    cases=[]
    sequence=0
    for variant in ('sentinel','original'):
        for bs in ((32,) if args.phase=='smoke' else (32,64,128,256)):
            for backend in ('mte','urma'):
                for phase in (('smoke',) if args.phase=='smoke' else ('perf','profile')):
                    sequence+=1
                    prefix='sentinel' if variant=='sentinel' else 'pr3'
                    name=f'{prefix}-32p-bs{bs}-{args.batch}-{phase}-{backend}'
                    if name in {row['case'] for row in cached}:
                        def verify(node):
                            config=dict(case=name,rank=NODES.index(node),backend=backend,bs=bs,phase=phase)
                            code,out,err=remote(node,'python3 /home/cyj/combine32-compare/recipe/node_case.py --verify-json '+shlex.quote(json.dumps(config)),timeout=30)
                            (report/(name+'-node'+str(node)+'-resume-check.log')).write_text(out+'\n'+err)
                            return dict(exit_code=code,status='PASS' if code==0 else 'FAILED_VERIFY')
                        verified=collect_parallel(verify)
                        assert all(row['exit_code']==0 for row in verified),'CACHED_CASE_VALIDATION_FAILED'
                        summary=next(row for row in cached if row['case']==name)
                        cases.append(summary)
                        print(json.dumps(dict(summary,reused=True)),flush=True)
                        continue
                    states,ready=wait_idle(args.idle_timeout,args.idle_interval,report/'idle-monitor.json',args.idle_stable)
                    (report/(name+'-idle.json')).write_text(json.dumps(states))
                    if not ready:
                        print(json.dumps(dict(stage='WAITING_FOR_IDLE',case=name,nodes=states)))
                        return 3
                    def launch(node):
                        config=dict(case=name,rank=NODES.index(node),variant=variant,backend=backend,bs=bs,phase=phase,
                            port=60320+sequence,domain=432+sequence)
                        command='python3 /home/cyj/combine32-compare/recipe/node_case.py --config-json '+shlex.quote(json.dumps(config))
                        code,out,err=remote(node,command)
                        (report/(name+'-node'+str(node)+'.log')).write_text(out+'\n'+err)
                        parsed=[json.loads(line) for line in out.splitlines() if line.startswith('{')]
                        selected=[r for r in parsed if r.get('case_summary')]
                        if len(selected)!=1:
                            return dict(exit_code=code or 1,status='INVALID_NODE_RECEIPT')
                        row=selected[0]
                        assert row['exit_code']==code
                        return row
                    rows=collect_parallel(launch)
                    (report/(name+'-results.json')).write_text(json.dumps(rows,indent=2))
                    if not all(row.get('status')=='PASS' and row['exit_code']==0 for row in rows):
                        print(json.dumps(dict(stage='CASE_FAILED',case=name,nodes=rows)))
                        return 1
                    summary=dict(case=name,variant=variant,backend=backend,bs=bs,phase=phase,ranks=sum(row['ranks'] for row in rows),
                        traces=sum(row['phase_traces'] for row in rows),output_checked=all(row['output_checked'] for row in rows))
                    assert summary['ranks']==32
                    cases.append(summary)
                    (report/'progress.json').write_text(json.dumps(cases,indent=2))
                    print(json.dumps(summary),flush=True)
    (report/'complete.json').write_text(json.dumps(dict(cases=cases,finished=datetime.datetime.now(datetime.timezone.utc).isoformat()),indent=2))
    print(json.dumps(dict(stage='COMPLETE',batch=args.batch,cases=len(cases),profiled_ranks=sum(row['traces'] for row in cases))))
    return 0


if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps(dict(stage='CONTROLLER_ERROR',error=type(error).__name__,detail=str(error)[:200])))
        sys.exit(1)
