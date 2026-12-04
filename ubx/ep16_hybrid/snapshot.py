"""Build and run the pinned EP16 timeout instrumentation, or query its saved evidence."""
import argparse
import json
from pathlib import Path
import re
import shlex

from run import DEPS, HERE, TOOLKIT, prepare, ssh

SNAPSHOT = r"""
from collections import Counter
from pathlib import Path
import json,sys
root=Path(sys.argv[1])
case=root/'bs32-full-rdma25-1'
all_stages={'sender':Counter(),'receiver':Counter()}
snapshots=Counter()
examples={}
for log in sorted(case.glob('rank*/worker.log')):
    lines=log.read_text(errors='replace').splitlines()
    for line in lines:
        if line.startswith('SNAPSHOT '):
            snapshots[line.split()[-1]]+=1
    checkpoints=[line for line in lines if line.startswith('EP16FLOW ')]
    if not checkpoints: continue
    row=[tuple(map(int, part.split(','))) for part in checkpoints[-1].split()[1:]]
    for core,event,token in row:
        all_stages['sender' if core<24 else 'receiver'][event]+=1
    if log.parent.name in ('rank0','rank2'):
        examples[log.parent.name]=row
status=root/'build-status.txt'
errors=[]
if status.is_file() and status.read_text().strip()!='complete 0':
    errors=[line.replace(str(root),'<run>')[:200] for line in (root/'build.log').read_text(errors='replace').splitlines()
            if 'error:' in line][:5]
print(json.dumps(dict(build=status.read_text().strip() if status.is_file() else None,errors=errors,
                      stages=all_stages,snapshot_codes=snapshots,examples=examples,
                      summary=(case/'summary.json').exists()),separators=(',',':')))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text())
    revision = args['revision']
    assert re.fullmatch('[a-f0-9]{40}', revision)
    phase = args['phase']
    assert phase in ('build', 'run', 'status')
    root = '/root/ubx-ep16-hybrid-' + revision[:12]
    log = Path.cwd() / f'ep16-timeout-snapshot-{phase}.log'
    if phase == 'build' and prepare(root, revision, log):
        print(json.dumps(dict(revision=revision, built=True), separators=(',', ':')))
        return 0

    execution = None
    if phase == 'run':
        shell = ('set -e; source ' + shlex.quote(TOOLKIT) + ' >/dev/null; export LD_LIBRARY_PATH='
                 + shlex.quote(DEPS + '/runtime-install/lib:' + DEPS + '/runtime-install/lib64:' + root + '/dispatch-build')
                 + ':"${LD_LIBRARY_PATH:-}"; exec ' + shlex.join(
                     ['python3', '-', root, revision, '32', '1', '25', '2', '0']))
        result = ssh(['bash', '-lc', shell], log, timeout=490, data=(HERE/'run_remote.py').read_bytes())
        execution = result.returncode
    report = ssh(['python3', '-', root], log, data=SNAPSHOT.encode(), timeout=45)
    data = json.loads(report.stdout) if report.returncode == 0 else None
    print(json.dumps(dict(revision=revision, execution=execution, ssh_exit=report.returncode,
                          evidence=data), separators=(',', ':')))
    return int(report.returncode != 0)


if __name__ == '__main__':
    raise SystemExit(main())
