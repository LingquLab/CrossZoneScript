"""Run one metadata-only adapter probe, or read its saved receipt without replay."""
import argparse
import json
import pathlib
import subprocess

from ep32_run_bounded_phase import REVISION, claim_owner, receipt_path
from ssh_login import is_selected_green, ssh_options

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True)
args = json.loads(pathlib.Path(parser.parse_args().args_file).read_text())
mode = args['mode']
assert type(mode) is int and 0 <= mode <= 2
read_only = args.get('read', False)
assert type(read_only) is bool
if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
if args.get('local', False):
    errors = []
    for suffix in ('', '-read'):
        path = pathlib.Path('ep32-' + REVISION[:12] + '-metadata-' + str(mode) + suffix + '.log')
        lines = path.read_text(errors='replace').splitlines() if path.exists() else []
        selected = [line for line in lines if line.startswith(('AssertionError:', 'RuntimeError:', 'OSError:', 'FileNotFoundError:', 'TimeoutError:'))]
        errors.append((selected[-1] if selected else 'No selected exception in saved SSH output')[:140])
    output = json.dumps({'mode': mode, 'saved_errors': errors}, separators=(',', ':'))
    assert len(output.encode()) <= 400
    print(output)
    raise SystemExit(0)
assert claim_owner('metadata')['owns']
prior = json.loads(receipt_path('build').read_text())
assert prior['revision'] == REVISION and prior['passed']
root = '/root/deepep-rdma-' + REVISION[:12]
remote = r'''
import json,pathlib,subprocess,sys,time
root=pathlib.Path(sys.argv[1]); mode=int(sys.argv[2]); read_only=sys.argv[3]=='read'
receipt=root/('metadata-mode'+str(mode)+'.json')
log=receipt.with_suffix('.log')
if read_only:
 print(receipt.read_text())
 raise SystemExit(0)
assert not receipt.exists() and not log.exists(), 'Saved probe exists; do not replay'
if mode:
 assert json.loads((root/('metadata-mode'+str(mode-1)+'.json')).read_text())['passed']
def idle():
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=15)
 return p.returncode==0 and 'No process in device.' in p.stdout
assert idle(), 'Device0 busy or occupancy indeterminate'
build=root/'build/experiments/ubx_dispatch'
command=[str(build/'deepep_rdma_view_hardware'),'0',str(mode),str(build/'deepep_rdma_view_probe.o')]
started=time.time()
with log.open('xb') as output:
 try:
  code=subprocess.run(command,stdout=output,stderr=subprocess.STDOUT,timeout=80).returncode
 except subprocess.TimeoutExpired:
  code=124
records=[]
for line in log.read_text(errors='replace').splitlines():
 if line.startswith('{'):
  try: records.append(json.loads(line))
  except json.JSONDecodeError: pass
state=records[-1] if records else {}
idle_after=idle()
result={'mode':mode,'exit':code,'idle_after':idle_after,'passed':code==0 and idle_after and state.get('metadata_only') is True,'probe':state}
# Full logs, absolute times and binary hashes remain local to the test host.
receipt.write_text(json.dumps(result,separators=(',',':')))
(root/('metadata-mode'+str(mode)+'-time.json')).write_text(json.dumps({'started':started,'ended':time.time()}))
print(receipt.read_text())
'''
shell = '. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\n'
shell += "python3 - \"$@\" <<'PY'\n" + remote + '\nPY\n'
completed = subprocess.run(
    ['ssh', *ssh_options(), 'root@90.90.93.86', 'bash', '-s', '--', root,
     str(mode), 'read' if read_only else 'run'],
    input=shell.encode(), capture_output=True, timeout=120)
pathlib.Path('ep32-' + REVISION[:12] + '-metadata-' + str(mode) + ('-read' if read_only else '') + '.log').write_bytes(completed.stdout + completed.stderr)
assert completed.returncode == 0, 'Inspect saved metadata SSH evidence; no automatic replay'
result = json.loads(completed.stdout)
output = json.dumps(result, separators=(',', ':'))
assert len(output.encode()) <= 400
print(output)
raise SystemExit(0 if read_only or result['passed'] else 1)
