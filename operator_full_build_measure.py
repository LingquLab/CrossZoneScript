"""Build a pinned full verifier, run once, then retain and convert the last available trace.

An actual test failure remains a nonzero result even when saved-evidence collection
succeeds. Never reboot or reset the server and never rerun an existing trial.
"""
import argparse
import json
from pathlib import Path
import runpy
import sys


def invoke(path, arguments, filename):
    file=Path(filename);file.write_text(json.dumps(arguments),encoding='utf-8')
    previous=sys.argv
    try:
        sys.argv=[str(path),'--args-file',str(file)]
        runpy.run_path(str(path),run_name='__main__')
    finally:
        sys.argv=previous


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    folder=Path(__file__).resolve().parent
    if args.get('previous_trial'):
        invoke(folder/'operator_full_attempt_read.py',dict(args,trial=args['previous_trial']),
               'operator-full-previous-attempt.args.json')
    stage=dict(args,operator_only=False,operator_test=True,qualification='',tail_diagnostics=False,sq_diagnostics=False)
    invoke(folder/'shared24/observer_stage.py',stage,'operator-full-stage.args.json')
    if args.get('clear_occupants',False):
        # The user explicitly authorized terminating holders before this experiment.
        assert args['host'] in ('root@90.90.93.184','root@90.90.93.79','root@90.90.93.188'), 'cleanup restricted to authorized servers'
        expected_host='root-'+args['host'].rsplit('.',1)[1]
        label='operator-full-'+args['revision'][:12]+'-'+args.get('trial','trial1')+'-release'
        remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
        release=remote(args['host'],['python3','-I','-',label,expected_host]+(['allow-npu-query-unknown'] if args.get('allow_unknown_npu_query') else []),
                       (folder/'shared24/release_devices79.py').read_bytes(),timeout=160)
        Path(label+'.green.log').write_bytes(release.stdout+release.stderr)
        assert release.returncode==0, 'resource cleanup failed; retained receipt; no test launched'
        receipt=json.loads(release.stdout)
        assert receipt['ready'] and receipt['phase']=='complete'
        print(json.dumps({'resource_cleanup':{'host':receipt['host'],'ready':True,
            'before_process_count':receipt['before']['process_count'],
            'after_process_count':receipt['after']['process_count'],
            'signaled_pids':sorted({row['pid'] for row in receipt['signals']}),
            'receipt':'/root/'+label+'.json'}}),flush=True)
    test_exit=0
    try:
        invoke(folder/'operator_full_run.py',args,'operator-full-run.args.json')
    except SystemExit as result:
        if result.code not in (None,0,10):raise
        test_exit=result.code or 0
    report=Path('operator-full-'+args['revision'][:12]+'-'+args.get('trial','trial1')+'.green.json')
    measured=json.loads(report.read_text(encoding='utf-8'))
    # 失败轮次的原始证据留在服务器；trace-only模式仅下载已验证通过的轮次。
    if measured['trace_count'] and (not args.get('trace_only',False) or test_exit==0):
        invoke(folder/'operator_full_trace_download.py',args,'operator-full-download.args.json')
        invoke(folder/'operator_full_trace_convert.py',args,'operator-full-convert.args.json')
    else:
        print(json.dumps({'trace_available':False,'evidence':measured['evidence']}))
    print(json.dumps({'measurement_collected':True,'validation_passed':test_exit==0,
                      'test_exit':test_exit,'rerun':False,'reboot':False}))
    raise SystemExit(test_exit)


if __name__=='__main__':
    main()
