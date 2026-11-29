"""Compare one and 56 AIVs with independent queue metadata; never submit NIC work."""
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
remote = r'''
import json,pathlib,subprocess,sys,time
root=pathlib.Path(sys.argv[1]); read_only=sys.argv[2]=='read'
receipt=root/'metadata-device1-grid.json'
if read_only:
 print(receipt.read_text())
 raise SystemExit(0)
assert not receipt.exists(), 'Grid sequence already recorded; do not replay'
def idle():
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','1'],capture_output=True,text=True,timeout=15)
 return p.returncode==0 and 'No process in device.' in p.stdout
build=root/'build/experiments/ubx_dispatch'
result={'device':1,'passed':False,'cases':[]}
for mode,cores in ((3,1),(3,56),(4,1),(4,56)):
 label='metadata-device1-mode'+str(mode)+'-cores'+str(cores)
 log=root/(label+'.log')
 assert not log.exists(), 'Prior grid case exists; do not replay'
 if not idle():result['blocked_before_cores']=cores;break
 command=[str(build/'deepep_rdma_view_hardware'),'1',str(mode),str(build/'deepep_rdma_view_probe.o'),str(cores)]
 started=time.time()
 with log.open('xb') as output:
  try: code=subprocess.run(command,stdout=output,stderr=subprocess.STDOUT,timeout=80).returncode
  except subprocess.TimeoutExpired: code=124
 records=[]
 for line in log.read_text(errors='replace').splitlines():
  if line.startswith('{'):
   try:records.append(json.loads(line))
   except json.JSONDecodeError:pass
 state=records[-1] if records else {}
 after=idle()
 passed=code==0 and after and state.get('metadata_only') is True and state.get('cores')==cores and state.get('kernel_status')==0 and state.get('copy_status')==0 and state.get('completed')==7 and state.get('bad_cores')==0 and state.get('wire_matches') is True and (mode!=4 or state.get('epoch_matches') is True)
 case={'mode':mode,'cores':cores,'exit':code,'kernel':state.get('kernel_status'),'bad':state.get('bad_cores'),'wire':state.get('wire_matches'),'idle':after,'passed':passed}
 if mode==4:case['epoch']=state.get('epoch_matches')
 if not passed:case.update({'completed':state.get('completed'),'first_bad':state.get('first_bad_core')})
 result['cases'].append(case)
 (root/(label+'-time.json')).write_text(json.dumps({'started':started,'ended':time.time()}))
 receipt.write_text(json.dumps(result,separators=(',',':')))
 if not passed:break
result['passed']=len(result['cases'])==4 and all(case['passed'] for case in result['cases'])
receipt.write_text(json.dumps(result,separators=(',',':')))
print(receipt.read_text())
'''
root = '/root/deepep-rdma-' + REVISION[:12]
shell = '. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\n'
shell += "python3 - \"$@\" <<'PY'\n" + remote + '\nPY\n'
completed = subprocess.run(['ssh', *ssh_options(), 'root@' + host, 'bash', '-s', '--', root,
                            'read' if read_only else 'run'], input=shell.encode(), capture_output=True, timeout=250)
pathlib.Path('ep32-' + REVISION[:12] + '-grid' + ('-read' if read_only else '') + '.log').write_bytes(completed.stdout + completed.stderr)
assert completed.returncode == 0, 'Inspect saved grid evidence; no automatic replay'
result = json.loads(completed.stdout)
output = json.dumps(result, separators=(',', ':'))
assert len(output.encode()) <= 500
print(output)
raise SystemExit(0 if read_only or result['passed'] else 1)
