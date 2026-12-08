"""Read saved EP16 case status and independently verify retained full-profile traffic, without rerunning tests."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE=Path(__file__).resolve().parent


def read(script,args,filename):
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
        request=Path(folder)/'args.json'
        request.write_text(json.dumps(args),encoding='utf-8')
        result=subprocess.run([sys.executable,str(HERE/script),'--args-file',str(request)],
                              capture_output=True,timeout=600)
    Path(filename).write_bytes(result.stdout+result.stderr)
    assert result.returncode==0, script
    return json.loads(result.stdout)


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument('--args-file',type=Path,required=True)
    args=json.loads(cli.parse_args().args_file.read_text(encoding='utf-8'))
    status=read('status_profile_matrix.py',dict(revision=args['revision'],attempt=args['attempt'],cases=args['cases']),
                'saved-status-report.log')
    assert all(case['ssh_exit']==0 for case in status['cases'])
    split=read('check_split.py',dict(cases=args['split_cases']),'saved-split-report.log')
    assert len(split['results'])==len(args['split_cases'])
    traffic_ok=all(row['available'] and row['source_mem_mismatch_count']==0 and row['active_mismatch_count']==0
                   and row['counters']['samples']==384 and row['counters']['mismatches']==0
                   for row in split['results'])
    report=dict(status=status,split=split,traffic_checks_passed=traffic_ok)
    Path('saved-status-and-split.json').write_text(json.dumps(report,separators=(',',':')))
    print(json.dumps(report,separators=(',',':')))
    return 0 if traffic_ok else 1


if __name__=='__main__':
    raise SystemExit(main())
