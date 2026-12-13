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
    stage=dict(args,operator_only=False,operator_test=True,qualification='',tail_diagnostics=False,sq_diagnostics=False)
    invoke(folder/'shared24/observer_stage.py',stage,'operator-full-stage.args.json')
    test_exit=0
    try:
        invoke(folder/'operator_full_run.py',args,'operator-full-run.args.json')
    except SystemExit as result:
        if result.code not in (None,0,10):raise
        test_exit=result.code or 0
    report=Path('operator-full-'+args['revision'][:12]+'-'+args.get('trial','trial1')+'.green.json')
    measured=json.loads(report.read_text(encoding='utf-8'))
    if measured['trace_count']:
        invoke(folder/'operator_full_trace_download.py',args,'operator-full-download.args.json')
        invoke(folder/'operator_full_trace_convert.py',args,'operator-full-convert.args.json')
    else:
        print(json.dumps({'trace_available':False,'evidence':measured['evidence']}))
    print(json.dumps({'measurement_collected':True,'validation_passed':test_exit==0,
                      'test_exit':test_exit,'rerun':False,'reboot':False}))
    raise SystemExit(test_exit)


if __name__=='__main__':
    main()
