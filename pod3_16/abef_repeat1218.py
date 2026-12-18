"""58/59 再测同一 ABEF；保留已有长尾数据，仅清理已授权名称的 VLLM worker。"""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shlex
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'pod2_32')]
import abef1218 as experiment
from abef_fixture1218 import sources as original_sources
from sparse_contract1217 import ROOT

BATCH = 'pod3abefrepeat1218'
RECIPE = PurePosixPath((ROOT / BATCH / 'ep16/recipe').as_posix())
OUTPUT = Path('D:/1-code/261209_mega/profiling/1218_pod3_abef_repeat_ep16')
PRIOR_BATCH = 'pod3abefretry1218'
BENCH_SHA = '460f8b217c96904c69480b9729da42af45112792d86566bd87e6a33b26b55af2'


def sources():
    original = original_sources()
    files = {name: text.replace('pod3abef1218', BATCH).replace('63861', '63901').replace('2861', '2901')
             for name, text in original.items()}
    for name in ('abba_pushonly_bench.py', 'abba_pushonly_common.py'):
        assert files[name] == original[name], 'ABEF_REPEAT_MEASUREMENT_SOURCE_CHANGED'
    assert hashlib.sha256(files['abba_pushonly_bench.py'].encode()).hexdigest() == BENCH_SHA
    for name, text in files.items():
        compile(text, name, 'exec')
    return files


def configure():
    experiment.NODES = [58, 59]
    experiment.RECIPE = RECIPE
    experiment.OUTPUT = OUTPUT
    experiment.sources = sources
    experiment.EXPORT_PREFIX = 'abrep-'
    experiment.driver.OUTPUT = OUTPUT


def guard_and_clear_named_workers():
    helper = (HERE / 'stop_named_vllm1218.py').read_text().replace(PRIOR_BATCH, BATCH)
    assert PRIOR_BATCH not in helper
    compile(helper, 'stop_named_vllm_repeat1218.py', 'exec')
    program = 'import concurrent.futures as cf,fcntl,json,pathlib,shlex,subprocess as sp\n'
    program += 'opts=' + repr(experiment.OPTS) + '\nhelper=' + repr(helper) + '\n'
    program += 'recipe=pathlib.Path(' + repr(str(RECIPE)) + ')\n'
    program += '''root=pathlib.Path('/home/cyj/combine32-compare')
prior=root/'pod3abefretry1218/ep16/reports/perf'
prior_lock=(prior/'controller.lock').open('a');fcntl.flock(prior_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
state=json.loads((prior/'controller-state.json').read_text())
assert state['status']=='EXITED' and state['exit_code']==0,'PRIOR_ABEF_NOT_SUCCESSFULLY_EXITED'
complete=json.loads((prior/'complete.json').read_text())
assert len(complete)==1 and complete[0]['nodes']==[58,59] and complete[0]['ranks']==16
assert complete[0]['revision']=='433b607cfbc9563b37839cf27f98e1d993003941'
receipts=json.loads((prior/(complete[0]['case']+'-results.json')).read_text())
assert sorted(row['node'] for row in receipts)==[58,59]
assert all(row['status']=='PASS' and row['exit_code']==row['process_exit']==0 and row['host_lock_held'] for row in receipts)
report=recipe.parent/'reports/perf'
lock=(report/'controller.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
current=report/'controller-state.json'
if current.is_file():
 saved=json.loads(current.read_text())
 assert saved['status']=='EXITED' and saved['exit_code']==3,'REPEAT_PRIOR_EFFECTS_REQUIRE_INSPECTION'
assert not (report/'complete.json').exists() and not (report/'progress.json').exists()
assert not list(report.glob('*-results.json')),'REPEAT_NODE_RESULTS_REQUIRE_INSPECTION'
assert json.loads((report/'nodes.json').read_text())==[58,59]
def one(node):
 command='python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')+' --node '+str(node)
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],input=helper,capture_output=True,text=True,timeout=100)
 (report/('vllm-cleanup-node'+str(node)+'.log')).write_text(result.stdout+'\\n'+result.stderr)
 rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
 assert result.returncode==0 and len(rows)==1,'REPEAT_NAMED_VLLM_CLEANUP_FAILED'
 assert rows[0]['ordinary_python_processes_signalled']==0
 return rows[0]
with cf.ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(one,[58,59]))
receipt=dict(stage='ABEF_REPEAT_PRIOR_SAVED_AND_NAMED_CLEANUP_COMPLETE',prior_controller_state=state,
 prior_case=complete[0]['case'],prior_data_preserved=True,nodes=nodes,new_npu_tests=0)
(report/'vllm-cleanup.json').write_text(json.dumps(receipt,indent=2))
print(json.dumps(receipt,separators=(',',':')),flush=True)
'''
    code, rows = experiment.driver.relay('python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())'),
        source=program, timeout=140, label='abef-repeat-prior-and-vllm-check')
    assert code == 0 and len(rows) == 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path)
    args = parser.parse_args()
    params = json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {'phase': 'perf'}
    assert params in ({'phase': 'perf'}, {'phase': 'status'})
    configure()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    saved = experiment.status()
    if params['phase'] == 'status':
        return 0
    assert not saved['controller_running'], 'ABEF_REPEAT_CONTROLLER_ALREADY_RUNNING'
    if not saved['completed']:
        build = json.loads((experiment.BUILD_OUTPUT / 'build-complete.json').read_text(encoding='utf-8'))
        assert build['revision'] == experiment.PIN and build['nodes'] == [58, 59] and build['host_extension_rebuilt']
        if not (OUTPUT / 'test-setup-receipt.json').is_file():
            experiment.prepare()
        guard_and_clear_named_workers()
    previous = sys.argv
    try:
        sys.argv = [__file__]
        code = experiment.main()
    finally:
        sys.argv = previous
    if code:
        return code
    path = OUTPUT / 'perf-summary.json'
    result = json.loads(path.read_text(encoding='utf-8'))
    assert result['bench_sha256'] == BENCH_SHA and result['aligned_launches'] == 320
    result.update(stage='ABEF_REPEAT_PERFORMANCE_COMPLETE',prior_batch_preserved=PRIOR_BATCH,
        repeat_reason='User requested independent repeat after suspected process interference; cause not established',
        outliers_removed=False,new_profiling_cases=0)
    path.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    (OUTPUT / 'summary.json').write_text(json.dumps({'perf': result}, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key:value for key,value in result.items() if key not in ('round_max_us','blocks','per_rank')},
                     separators=(',',':')), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
