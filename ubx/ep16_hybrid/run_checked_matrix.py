"""Run a serial profile matrix and verify traffic counts for successful full-profile cases."""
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
    assert 1<=len(args['cases'])<=10
    run=subprocess.run([sys.executable,str(HERE/'run_profile_matrix.py'),'--args-file',str(path)],
                       capture_output=True,timeout=18600)
    Path('checked-matrix-run.log').write_bytes(run.stdout+run.stderr)
    report=json.loads(run.stdout)
    cases=[[args['revision'],row['bs'],row['percent'],args['attempt']]
           for row in report['results'] if row.get('passed') and row['profile_mode']=='full']
    cases.extend(args.get('saved_cases', []))
    for row in report['results']:
        if not row.get('passed') or row['profile_mode']!='full':
            continue
        for role,phase,samples in args.get('required_planning_stages', []):
            assert row['planning_details'][role][phase][0]==samples, (row['bs'],role,phase)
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
    output=dict(performance=report,split=split,traffic_checks_passed=traffic_ok,
                traffic_checked_case_count=len(split['results']),
                all_benchmarks_passed=all(row.get('passed',False) for row in report['results']),
                failed_sizes=sorted({row['bs'] for row in report['results'] if row.get('passed') is False}),
                skipped_case_count=sum(bool(row.get('skipped')) for row in report['results']))
    Path('checked-matrix-result.json').write_text(json.dumps(output,separators=(',',':')),encoding='utf-8')
    print(json.dumps(output,separators=(',',':')))
    return 0 if run.returncode==0 and traffic_ok else 1


if __name__=='__main__':
    raise SystemExit(main())
