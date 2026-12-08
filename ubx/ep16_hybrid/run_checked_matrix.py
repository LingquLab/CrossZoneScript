"""Run a serial full-profile matrix and verify saved MEM, RDMA and payload counts."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE=Path(__file__).resolve().parent


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument('--args-file',type=Path,required=True)
    path=cli.parse_args().args_file
    args=json.loads(path.read_text(encoding='utf-8'))
    assert 1<=len(args['cases'])<=3 and all(mode=='full' for _,_,mode in args['cases'])
    run=subprocess.run([sys.executable,str(HERE/'run_profile_matrix.py'),'--args-file',str(path)],
                       capture_output=True,timeout=5600)
    Path('checked-matrix-run.log').write_bytes(run.stdout+run.stderr)
    report=json.loads(run.stdout)
    cases=[[args['revision'],row['bs'],row['percent'],args['attempt']]
           for row in report['results'] if row.get('passed')]
    cases.extend(args.get('saved_cases', []))
    split={'results':[]}
    if cases:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temporary:
            request=Path(temporary)/'check.json'
            request.write_text(json.dumps(dict(cases=cases)),encoding='utf-8')
            check=subprocess.run([sys.executable,str(HERE/'check_split.py'),'--args-file',str(request)],
                                 capture_output=True,timeout=120)
        Path('checked-matrix-split.log').write_bytes(check.stdout+check.stderr)
        assert check.returncode==0
        split=json.loads(check.stdout)
    traffic_ok=all(row['available'] and row['source_mem_mismatch_count']==0
                   and row['active_mismatch_count']==0 and row['counters']['samples']==384
                   and row['counters']['mismatches']==0 for row in split['results'])
    output=dict(performance=report,split=split,traffic_checks_passed=traffic_ok)
    Path('checked-matrix-result.json').write_text(json.dumps(output,separators=(',',':')),encoding='utf-8')
    print(json.dumps(output,separators=(',',':')))
    return 0 if run.returncode==0 and traffic_ok else 1


if __name__=='__main__':
    raise SystemExit(main())
