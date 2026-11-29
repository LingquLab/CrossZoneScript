"""Run the three metadata stages on explicitly inventoried NPU1, stopping on failure."""
import argparse
import json
import pathlib
import subprocess

from ep32_run_bounded_phase import REVISION, claim_owner, receipt_path
from ssh_login import is_selected_green, ssh_options

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True)
args = json.loads(pathlib.Path(parser.parse_args().args_file).read_text())
read_only = args.get('read', False)
assert type(read_only) is bool
if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
assert claim_owner('metadata')['owns']
prior = json.loads(receipt_path('build').read_text())
assert prior['revision'] == REVISION and prior['passed']
inventory = json.loads(pathlib.Path(__file__).with_name('metadata_probe_env_list.json').read_text())
assert inventory['version'] == 1 and inventory['defaults']['devices'] == [1]
host = inventory['environments'][0]['host']
assert host == '90.90.93.86'
root = '/root/deepep-rdma-' + REVISION[:12]
remote = r'''
import json,pathlib,subprocess,sys,time
root=pathlib.Path(sys.argv[1]); device=int(sys.argv[2]); read_only=sys.argv[3]=='read'
receipt=root/('metadata-device'+str(device)+'-sequence.json')
if read_only:
 print(receipt.read_text())
 raise SystemExit(0)
assert not receipt.exists(), 'Sequence already recorded; do not replay'
def idle():
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=15)
 return p.returncode==0 and 'No process in device.' in p.stdout
assert idle(), 'Selected NPU busy or occupancy indeterminate; no kernel launched'
build=root/'build/experiments/ubx_dispatch'
result={'device':device,'passed':False,'cases':[]}
for mode in range(4):
 label='metadata-device'+str(device)+'-mode'+str(mode)
 log=root/(label+'.log'); timing=root/(label+'-time.json')
 assert not log.exists(), 'Prior mode exists; do not replay'
 if not idle():
  result['blocked_before_mode']=mode
  break
 started=time.time()
 command=[str(build/'deepep_rdma_view_hardware'),str(device),str(mode),str(build/'deepep_rdma_view_probe.o')]
 with log.open('xb') as output:
  try: code=subprocess.run(command,stdout=output,stderr=subprocess.STDOUT,timeout=80).returncode
  except subprocess.TimeoutExpired: code=124
 records=[]
 for line in log.read_text(errors='replace').splitlines():
  if line.startswith('{'):
   try: records.append(json.loads(line))
   except json.JSONDecodeError: pass
 state=records[-1] if records else {}
 after=idle()
 bits=''.join('1' if x else '0' for x in state.get('matches',[]))
 case={'mode':mode,'exit':code,'kernel':state.get('kernel_status'),'completed':state.get('completed'),'matches':bits,'idle':after}
 if mode==3:case['wire']=state.get('wire_matches')
 result['cases'].append(case)
 timing.write_text(json.dumps({'started':started,'ended':time.time()}))
 # Preserve a partial receipt after each actual launch, including failures.
 receipt.write_text(json.dumps(result,separators=(',',':')))
 if code or not after or bits!='1111111' or state.get('copy_status')!=0 or (mode==3 and not case['wire']):break
result['passed']=len(result['cases'])==4 and all(c['exit']==0 and c['idle'] and c['matches']=='1111111' and c.get('wire',True) for c in result['cases'])
receipt.write_text(json.dumps(result,separators=(',',':')))
print(receipt.read_text())
'''
shell = '. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\n'
shell += "python3 - \"$@\" <<'PY'\n" + remote + '\nPY\n'
completed = subprocess.run(['ssh', *ssh_options(), 'root@' + host, 'bash', '-s', '--', root, '1',
                            'read' if read_only else 'run'], input=shell.encode(), capture_output=True, timeout=350)
pathlib.Path('ep32-' + REVISION[:12] + '-metadata-sequence' + ('-read' if read_only else '') + '.log').write_bytes(completed.stdout + completed.stderr)
assert completed.returncode == 0, 'Inspect saved sequence SSH evidence; do not replay'
result = json.loads(completed.stdout)
output = json.dumps(result, separators=(',', ':'))
assert len(output.encode()) <= 450
print(output)
raise SystemExit(0 if read_only or result['passed'] else 1)
