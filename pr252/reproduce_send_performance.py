"""Bridge entry for the retained eight-rank ma-0 send performance fixture."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', required=True)
    options = parser.parse_args()
    args = json.loads(Path(options.args_file).read_text(encoding='utf-8'))
    assert args in ({'run': '20261201-r1'}, {'run': '20261201-r2'})
    run = args['run']
    source = Path(__file__).with_name('reproduce_send_performance_remote.py').read_text(encoding='utf-8')
    command = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
               'ma-0', 'python3', '-', run]
    try:
        completed = subprocess.run(command, input=source, capture_output=True, text=True,
                                   encoding='utf-8', errors='replace', timeout=5350)
    except subprocess.TimeoutExpired:
        sys.stderr.write('ma-0 performance SSH deadline: inspect effects before another attempt\n')
        return 1
    for label, text in [('stdout', completed.stdout), ('stderr', completed.stderr)]:
        with Path('ma0-send-performance-' + run + '.' + label).open('x', encoding='utf-8') as output:
            output.write(text)
    try:
        evidence = json.loads(completed.stdout)
    except ValueError:
        sys.stderr.write(json.dumps({'host': 'ma-0', 'sshExitCode': completed.returncode,
                                    'error': 'remote evidence invalid; inspect saved output'}) + '\n')
        return 1
    print(json.dumps(evidence))
    if completed.returncode or evidence.get('status') != 'passed':
        fields = ('host', 'status', 'deviceTestsRun', 'stage', 'errorClass', 'detail', 'savedResult')
        brief = {k: evidence[k] for k in fields if k in evidence}
        brief['runs'] = [{k: run[k] for k in ('case', 'exitCode', 'cleanupConfirmed', 'errorClass', 'detail')
                          if k in run} for run in evidence.get('runs', [])]
        sys.stderr.write(json.dumps(brief) + '\n')
        return 1
    assert len(evidence['runs']) == 7 and len(evidence['summaries']) == 3
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
