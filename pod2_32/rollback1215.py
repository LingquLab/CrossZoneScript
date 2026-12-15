"""停止已撤回实验，恢复原脚本，复测并对比历史 BS256 MTE 性能。"""
import json
import argparse
from pathlib import Path, PurePosixPath
import shlex
import statistics
import subprocess as sp
import sys
import tarfile

import collect
import native_trace
from preload_build import base, OPTS

OUTPUT = Path('D:/1-code/261209_mega/profiling/1215_rollback')
REMOTE = PurePosixPath('/home/cyj/combine32-compare/rollback1215/recipe')
FILES = ('node_rollback1215.py','rollback1215_controller.py','node_pause_large.py','node_build.py','node_case.py','make_bench.py','controller.py')
REFERENCE = dict(original=dict(p50_us=121.3424988090992,p95_us=156.07575252652168),
                 sentinel=dict(p50_us=121.91550061106682,p95_us=157.2993479669094))


def execute(timing_only=False):
    OUTPUT.mkdir(parents=True,exist_ok=True)
    bundle = OUTPUT/'rollback-recipe.tar'
    with tarfile.open(bundle,'w') as tar:
        for name in FILES: tar.add(Path(__file__).with_name(name),arcname=name)
    extract = 'import pathlib,sys,tarfile,shutil;root=pathlib.Path('+repr(str(REMOTE))+');root.mkdir(parents=True,exist_ok=True)\n'
    extract += "with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as tar:\n for m in tar:\n  assert m.isfile() and m.name in "+repr(FILES)+"\n  with tar.extractfile(m) as src,(root/m.name).open('wb') as dst:shutil.copyfileobj(src,dst)\n"
    with bundle.open('rb') as source:
        result = sp.run([*base(),'python3 -c '+shlex.quote(extract)],stdin=source,capture_output=True,timeout=120)
    assert result.returncode==0,'ROLLBACK_BASTION_TRANSFER_FAILED'
    with bundle.open('rb') as source:
        result = sp.run([*base(),'cat > '+str(REMOTE/'bundle.tar')],stdin=source,capture_output=True,timeout=120)
    assert result.returncode==0,'ROLLBACK_RELAY_TRANSFER_FAILED'
    remote = 'import concurrent.futures as cf,json,os,pathlib,shlex,signal,subprocess as sp,sys\n'
    remote += 'recipe='+repr(str(REMOTE))+'\nopts='+repr(OPTS)+'\nextract='+repr(extract)+'\ntiming_only='+repr(timing_only)+'\n'
    remote += '''scope=pathlib.Path('/home/cyj/combine32-compare/routepreload1215')
scope.mkdir(exist_ok=True);(scope/'WITHDRAWN').write_text('Withdrawn by user. No more preload/arrival128 experiments.\\n')
scripts={str(scope/'recipe/preload_controller.py')}
stopped=[]
for entry in pathlib.Path('/proc').iterdir():
 if not entry.name.isdigit() or int(entry.name)==os.getpid():continue
 try:
  args=(entry/'cmdline').read_bytes().decode(errors='replace').split('\\0')[:-1]
  if any(arg in scripts for arg in args):os.kill(int(entry.name),signal.SIGTERM);stopped.append(int(entry.name))
 except (OSError,ValueError):pass
report=pathlib.Path(recipe).parent/'reports/run01';report.mkdir(parents=True,exist_ok=True)
def setup(node):
 command='python3 -c '+shlex.quote(extract)+' && python3 '+recipe+'/node_rollback1215.py --setup'
 with (pathlib.Path(recipe)/'bundle.tar').open('rb') as source:
  result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],stdin=source,capture_output=True,text=False,timeout=180)
 out=result.stdout.decode(errors='replace');err=result.stderr.decode(errors='replace')
 (report/('node'+str(node)+'-rollback.log')).write_text(out+'\\n'+err)
 rows=[json.loads(line) for line in out.splitlines() if line.startswith('{')]
 return dict(node=node,exit_code=result.returncode,evidence=rows)
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(setup,(65,66,67,68)))
print(json.dumps(dict(stage='ROLLBACK_FOUR_NODES',controllers_stopped=stopped,nodes=rows)),flush=True)
if not all(row['exit_code']==0 and len(row['evidence'])==1 and row['evidence'][0]['stage']=='ROLLBACK_NODE_READY' for row in rows):raise SystemExit(1)
sys.path.insert(0,recipe)
import rollback1215_controller
if timing_only:
 previous=report/'sentinel-32p-bs256-rollback1215-profile-mte-results.json'
 assert previous.is_file(),'MISSING_PRIOR_CORRECTNESS_RECEIPT'
 nodes=json.loads(previous.read_text())
 assert len(nodes)==4 and any(row.get('status')=='FAIL' for row in nodes),'PRIOR_CORRECTNESS_FAILURE_NOT_FOUND'
 print(json.dumps(dict(stage='ROLLBACK_KNOWN_CORRECTNESS_FAILURE',case='sentinel-32p-bs256-rollback1215-profile-mte',
  status='FAIL',nodes=[dict(node=row['node'],status=row.get('status'),exit_code=row['exit_code'],diagnostics=row.get('diagnostics',[])[:2]) for row in nodes],
  next_action='Measure original performance cases only; correctness failure remains unresolved')),flush=True)
raise SystemExit(rollback1215_controller.main(timing_only))
'''
    run = sp.run([*base(),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
                 input=remote,capture_output=True,text=True,timeout=3750)
    for attempt in range(1,100):
        log = OUTPUT/f'rollback-relay-{attempt:02d}.log'
        if not log.exists():
            log.write_text(run.stdout+'\n'+run.stderr,encoding='utf-8');break
    else: raise RuntimeError('ROLLBACK_LOG_LIMIT')
    rows = [json.loads(line) for line in run.stdout.splitlines() if line.startswith('{')]
    for row in rows: print(json.dumps(row,separators=(',',':')),flush=True)
    for row in rows:
        if row.get('stage')=='ROLLBACK_KNOWN_CORRECTNESS_FAILURE':
            (OUTPUT/'correctness-status.json').write_text(json.dumps(row,indent=2)+'\n',encoding='utf-8')
    if run.returncode not in (0,3):
        errors=[]
        for row in rows:
            for node in row.get('nodes',[]):
                if node.get('exit_code'):errors.append(str(node.get('node'))+': '+str(node.get('evidence',node.get('diagnostics',node.get('detail',''))))[:700])
            if row.get('stage')=='ROLLBACK_CONTROLLER_ERROR':errors.append(str(row))
        print('ROLLBACK_EXECUTION_FAILED','; '.join(errors)[:2500],file=sys.stderr)
    return run.returncode,[row for row in rows if row.get('ranks')==32]


def export(completed):
    for number in range(1,100):
        raw = OUTPUT/'raw'/f'export{number:02d}'
        if not raw.exists(): break
    else: raise RuntimeError('ROLLBACK_EXPORT_LIMIT')
    args = OUTPUT/'collect-args.json'
    args.write_text(json.dumps(dict(export_id=f'rollback1215-{number:02d}',cases=[row['case'] for row in completed],
        output_dir=str(raw),recipe_subdir='rollback1215/recipe',convert=False)),encoding='utf-8')
    old=sys.argv
    try:
        sys.argv=['collect.py','--args-file',str(args)]
        assert collect.main()==0
    finally:sys.argv=old
    plan=json.loads((raw/'meta/benchmark-plan.json').read_text())
    assert plan['rollback'] and plan['check_output']=='original: final profiling iteration only'
    runs=[]
    for case in completed:
        if case['phase']!='perf':continue
        names=json.loads((raw/('meta/phase-names-'+case['variant']+'.json')).read_text())
        row=native_trace.convert_case(raw/'cases'/case['case'],raw,names)
        runs.append(dict(row,repeat=case['repeat']))
    performance=[]
    for variant,reference in REFERENCE.items():
        records=[row for row in runs if row['variant']==variant]
        if not records:continue
        values=[value for row in records for value in row['round_max_us']]
        p50=statistics.median(values)
        delta=100*(p50/reference['p50_us']-1)
        performance.append(dict(variant=variant,runs=len(records),samples=len(values),p50_us=p50,
            p95_us=native_trace.percentile(values,.95),reference=reference,p50_delta_percent=delta,
            repeat_p50_us=[row['p50_us'] for row in records],within_5_percent=abs(delta)<=5))
    complete=len(runs)==6 and len(performance)==2 and all(row['runs']==3 for row in performance)
    consistent=complete and all(row['within_5_percent'] for row in performance)
    correctness=json.loads((OUTPUT/'correctness-status.json').read_text(encoding='utf-8')) if (OUTPUT/'correctness-status.json').exists() else None
    status=('TIMING_COMPLETE_CORRECTNESS_FAILED' if correctness else 'COMPLETE') if complete else 'PARTIAL'
    summary=dict(status=status,revisions=plan['revisions'],bs=256,ep=32,backend='mte',
                 routing='balanced',mode='LL1 combine-only',check_output='original final profiling iteration only',
                 original_bench_sha256=plan['generated']['bench.py'],performance=performance,per_run=runs,
                 consistency_criterion='absolute p50 difference <=5%; historical single capture is not a statistical equivalence test',
                 performance_consistent=consistent,correctness=correctness,raw=str(raw),
                 action='STOP_CURRENT_MODIFICATION' if consistent else 'REPORT_ONLY_NO_NEW_IMPLEMENTATION')
    (OUTPUT/'summary.json').write_text(json.dumps(summary,indent=2)+'\n',encoding='utf-8')
    (OUTPUT/'REPORT.md').write_text('BS256 EP32 MTE balanced 回退复测\n\n'+
        '\n'.join(f"{row['variant']}: p50 {row['p50_us']:.3f} us, p95 {row['p95_us']:.3f} us, 历史p50变化 {row['p50_delta_percent']:+.2f}%" for row in performance)+
        '\n\n'+('性能在5%工程复现范围内；停止当前修改。' if consistent else '尚未确认性能复现；保留回退状态，不继续预加载/128B修改。')+
        ('\n原Sentinel在原校验口径下出现正确性失败；本报告仅比较计时，未修复或豁免该失败。' if correctness else '')+'\n',encoding='utf-8')
    print(json.dumps(dict(stage='ROLLBACK_RESULTS',root=str(OUTPUT),completed_runs=len(completed),performance=performance,
                          performance_consistent=consistent,correctness_status='FAIL' if correctness else None,
                          action=summary['action']),separators=(',',':')),flush=True)
    return summary


def main(timing_only=False):
    code,completed=execute(timing_only)
    if code not in (0,3):return code
    if completed:export(completed)
    if code==3:
        print(json.dumps(dict(stage='ROLLBACK_WAITING_OR_BATCH_LIMIT',completed_runs=len(completed),root=str(OUTPUT))),flush=True)
    return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--timing-only',action='store_true')
    raise SystemExit(main(parser.parse_args().timing_only))
