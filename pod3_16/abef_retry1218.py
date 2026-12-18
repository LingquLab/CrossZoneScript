"""58/59独立复测；原失败case保留，worker和统计源码字节不变。"""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shlex
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'pod2_32')]
import abef1218 as experiment
import abef_status1218 as prior
from abef_fixture1218 import sources as original_sources
from sparse_contract1217 import ROOT

BATCH = 'pod3abefretry1218'
RECIPE = ROOT / BATCH / 'ep16/recipe'
OUTPUT = Path('D:/1-code/261209_mega/profiling/1218_pod3_abef_retry_ep16')


def sources():
    original = original_sources()
    files = {name: text.replace('pod3abef1218', BATCH).replace('63861', '63891').replace('2861', '2891')
             for name, text in original.items()}
    assert files['abba_pushonly_bench.py'] == original['abba_pushonly_bench.py']
    assert files['abba_pushonly_common.py'] == original['abba_pushonly_common.py']
    for name, text in files.items():
        compile(text, name, 'exec')
    return files


def verify_prior_failure():
    program = 'import concurrent.futures as cf,fcntl,json,pathlib,shlex,subprocess as sp\n'
    program += 'opts=' + repr(experiment.OPTS) + '\nnode_source=' + repr(prior.NODE) + '\n'
    program += """root=pathlib.Path('/home/cyj/combine32-compare');recipe=root/'pod3abef1218/ep16/recipe';report=recipe.parent/'reports/perf'
lock=(report/'controller.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
state=json.loads((report/'controller-state.json').read_text())
assert state['status']=='EXITED' and state['exit_code']==1
assert not (report/'complete.json').exists() and not (report/'progress.json').exists()
case='sentinel-16p-bs256-pod3abef1218-tokenmajor-perf-mte'
rows=json.loads((report/(case+'-results.json')).read_text())
assert len(rows)==2 and sorted(row['node'] for row in rows)==[58,59]
assert all(row['status']=='FAIL' and row['exit_code']==row['process_exit']==1 for row in rows)
def one(node):
 code='node='+str(node)+'\\n'+node_source
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],input=code,capture_output=True,text=True,timeout=35)
 evidence=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
 assert result.returncode==0 and len(evidence)==1,'PRIOR_ABEF_EFFECTS_UNAVAILABLE'
 row=evidence[0]
 assert row['case_exists'] and not row['active_task_pids'] and row['rank_record_files']==0,'OLD_ABEF_STILL_ACTIVE_OR_RECOVERABLE'
 return dict(node=node,no_active_old_test=True,rank_record_files=0)
with cf.ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(one,[58,59]))
print(json.dumps(dict(stage='ABEF_FAILED_CASE_PRESERVED_FOR_INDEPENDENT_RETEST',nodes=nodes,controller_state=state,new_npu_tests=0,processes_stopped=0)),flush=True)
"""
    code, rows = experiment.driver.relay('python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())'),
                                        source=program, timeout=70, label='abef-prior-failure-check')
    assert code == 0 and len(rows) == 1


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--args-file', type=Path)
    args = parser.parse_args(); params = json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {'phase':'perf'}
    assert params in ({'phase':'perf'}, {'phase':'status'})
    experiment.NODES = [58,59]; experiment.RECIPE = PurePosixPath(RECIPE.as_posix())
    experiment.OUTPUT = OUTPUT; experiment.sources = sources; experiment.EXPORT_PREFIX = 'abrt-'
    OUTPUT.mkdir(parents=True,exist_ok=True); experiment.driver.OUTPUT = OUTPUT
    if params['phase'] == 'status':
        experiment.status(); return 0
    verify_prior_failure()
    previous = sys.argv
    try:
        sys.argv = [__file__]
        code = experiment.main()
    finally:
        sys.argv = previous
    if code:
        return code
    path = OUTPUT/'perf-summary.json'
    result = json.loads(path.read_text(encoding='utf-8'))
    result.update(stage='ABEF_INDEPENDENT_RETEST_COMPLETE',prior_failed_case_preserved=True,new_profiling_cases=0)
    path.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    (OUTPUT/'summary.json').write_text(json.dumps({'perf':result},indent=2)+'\n',encoding='utf-8')
    print(json.dumps({key:value for key,value in result.items() if key not in ('round_max_us','blocks','per_rank')},separators=(',',':')),flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
