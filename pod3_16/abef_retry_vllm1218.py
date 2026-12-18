"""只清理名称匹配的VLLMWorker_DP，恢复58/59原复测；其他Python占用继续等。"""
import argparse
import json
from pathlib import Path, PurePosixPath
import shlex
import sys

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent/'pod2_32')]
import abef_retry1218 as retry


def clear_named_workers():
    helper=(HERE/'stop_named_vllm1218.py').read_text()
    program='import concurrent.futures as cf,fcntl,json,pathlib,shlex,subprocess as sp\n'
    program+='opts='+repr(retry.experiment.OPTS)+'\nhelper='+repr(helper)+'\n'
    program+='''recipe=pathlib.Path('/home/cyj/combine32-compare/pod3abefretry1218/ep16/recipe');report=recipe.parent/'reports/perf'
lock=(report/'controller.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
state=json.loads((report/'controller-state.json').read_text())
assert state['status']=='EXITED' and state['exit_code']==3
assert not (report/'complete.json').exists() and not (report/'progress.json').exists()
assert not list(report.glob('*-results.json')),'PRIOR_NODE_RESULTS_REQUIRE_INSPECTION'
assert json.loads((report/'nodes.json').read_text())==[58,59]
def one(node):
 command='python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')+' --node '+str(node)
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],input=helper,capture_output=True,text=True,timeout=100)
 (report/('vllm-cleanup-node'+str(node)+'.log')).write_text(result.stdout+'\\n'+result.stderr)
 rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
 assert result.returncode==0 and len(rows)==1,'NAMED_VLLM_CLEANUP_FAILED'
 return rows[0]
with cf.ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(one,[58,59]))
receipt=dict(stage='ABEF_RETEST_NAMED_VLLM_CLEANUP_COMPLETE',nodes=nodes,new_npu_tests=0)
(report/'vllm-cleanup.json').write_text(json.dumps(receipt,indent=2))
print(json.dumps(receipt,separators=(',',':')),flush=True)
'''
    code,rows=retry.experiment.driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),
                                          source=program,timeout=140,label='abef-retest-vllm-cleanup')
    assert code==0 and len(rows)==1


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=parser.parse_args();params=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert params=={'phase':'perf','stop_named_vllm_workers':True}
    experiment=retry.experiment
    experiment.NODES=[58,59];experiment.RECIPE=PurePosixPath(retry.RECIPE.as_posix())
    experiment.OUTPUT=retry.OUTPUT;experiment.sources=retry.sources;experiment.EXPORT_PREFIX='abrt-'
    experiment.driver.OUTPUT=retry.OUTPUT
    saved=experiment.status();assert not saved['controller_running'] and not saved['completed']
    clear_named_workers()
    previous=sys.argv
    try:
        sys.argv=[__file__]
        return retry.main()
    finally:sys.argv=previous


if __name__=='__main__':raise SystemExit(main())
