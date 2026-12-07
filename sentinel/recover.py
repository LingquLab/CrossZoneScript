"""核对本次验证进程全部退出后，归档被其他进程打断的单项输出，允许后续空闲时补测。"""
import argparse
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys


parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True, type=Path)
args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
key = Path(args['key'])
assert key.is_file()
remote = r'''import hashlib,json,os,shutil,sys,uuid
from pathlib import Path
root=Path(sys.argv[1]).resolve()
manifest=json.loads((root/'manifest.json').read_text())
assert manifest['root']==str(root)
assert manifest['candidate_revision']==sys.argv[2]
for value in manifest['files'].values():
    assert hashlib.sha256(Path(value['kernel']).read_bytes()).hexdigest()==value['kernel_sha256']
prefixes=[str(root/name) for name in ('candidate-install/','baseline-install/','validate.py','ranks.py')]
active=[]
for process in Path('/proc').iterdir():
    if not process.name.isdigit() or int(process.name)==os.getpid():
        continue
    try:
        command=(process/'cmdline').read_bytes().decode(errors='replace').split('\0')
    except OSError:
        continue
    if any(argument.startswith(prefix) for argument in command for prefix in prefixes):
        active.append(int(process.name))
assert not active,'Task-owned processes are still active; recovery has made no changes'
results=root/'results'
state_file=results/'state.json'
state=json.loads(state_file.read_text())
interrupted=[name for name,value in state.items() if value.get('status')=='interrupted']
assert len(interrupted)==1,'Expected exactly one interrupted point'
label=interrupted[0]
assert label.startswith('perf-') and state[label]['reason']=='foreign_process_detected'
folder=results/label
assert folder.is_dir()
folder.resolve().relative_to(results.resolve())
archive=results/'interrupted'/(label+'-'+uuid.uuid4().hex[:8])
archive.mkdir(parents=True)
(archive/'point.json').write_text(json.dumps(state[label],indent=2)+'\n')
(archive/'state-before.json').write_text(json.dumps(state,indent=2)+'\n')
shutil.move(str(folder),str(archive/'output'))
del state[label]
temporary=state_file.with_suffix('.tmp')
temporary.write_text(json.dumps(state,indent=2)+'\n')
temporary.replace(state_file)
print(json.dumps({'root':str(root),'candidate':manifest['candidate_revision'],
                  'task_processes_remaining':0,'archived_point':label,'archive':str(archive),
                  'completed_points_retained':len(state),
                  'passed_perf_points':sum(v.get('kind')=='perf' and v.get('status')=='passed' for v in state.values()),
                  'npu_tests_started':False}))
'''
command = [shutil.which('ssh'), '-n', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
           '-o', 'ConnectTimeout=12', '-i', str(key), '-p', str(args['port']),
           args['user'] + '@' + args['host'],
           'python3 -c ' + shlex.quote(remote) + ' ' + shlex.quote(args['root']) + ' ' + shlex.quote(args['candidate'])]
result = subprocess.run(command, capture_output=True, timeout=45)
if result.returncode:
    print(result.stderr.decode('utf-8', errors='replace')[-1000:], file=sys.stderr)
    raise SystemExit(1)
print(json.dumps(json.loads(result.stdout.decode('utf-8').splitlines()[-1])))
