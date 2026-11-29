"""Read one failed clock case and occupancy; do not calibrate or launch."""
import argparse
import concurrent.futures
import json
import pathlib
import subprocess
from ep32_run_bounded_phase import REVISION
from ssh_login import is_selected_green, ssh_options

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True)
bs = json.loads(pathlib.Path(parser.parse_args().args_file).read_text())['bs']
assert type(bs) is int and bs in (32,64,128)
if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
plan = json.loads(pathlib.Path('ep32-rdma-clock-plan-'+REVISION[:12]+'.json').read_text())
assert plan['revision'] == REVISION
prefix = 'ep32-rdma-clock-'+REVISION[:12]+'-bs'+str(bs)
remote = r'''
import json,pathlib,subprocess,sys
root=pathlib.Path(sys.argv[1]);label=sys.argv[2];out=root/'results'/label
logs=[root/(label+'-controller.log')]
logs+=sorted((root/'calibration'/label/'clock-calibration').glob('*.log'))
logs+=sorted(out.glob('rank*/worker.log'))
diagnostics=[]
for path in logs:
 if not path.exists():continue
 lines=path.read_text(errors='replace').splitlines()
 selected=[line.strip() for line in lines if any(word in line for word in ('AssertionError','RuntimeError','ERROR','failed','completion:','barrier local memory domain:'))]
 if selected:diagnostics.append({'kind':'worker' if path.name=='worker.log' else path.name,'error':selected[-1][-160:]})
idle=0;unknown=0
for device in range(16):
 try:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=3)
  if p.returncode==0 and 'No process in device.' in p.stdout:idle+=1
  elif p.returncode!=0 or 'Process id' not in p.stdout:unknown+=1
 except subprocess.TimeoutExpired:unknown+=1
print(json.dumps({'result_exists':out.exists(),'diagnostics':diagnostics,'idle':idle,'unknown':unknown}))
'''


def exceptions(path):
    if not path.exists():return []
    return [line.strip() for line in path.read_text(errors='replace').splitlines()
            if line.startswith(('AssertionError','RuntimeError','OSError:','ValueError:','FileNotFoundError:','TimeoutError:'))]


def read(index):
    host = ['90.90.93.86','90.90.93.83'][index]
    shell = '. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\n'
    shell += "python3 - \"$@\" <<'PY'\n"+remote+'\nPY\n'
    p = subprocess.run(['ssh',*ssh_options(),'root@'+host,'bash','-s','--',plan['root'],
                        plan['cases'][str(bs)]['label']+'-host'+str(index)],
                       input=shell.encode(),capture_output=True,timeout=100)
    pathlib.Path(prefix+'-diagnosis-host'+str(index)+'.log').write_bytes(p.stdout+p.stderr)
    assert p.returncode == 0, 'Read-only clock diagnosis failed'
    row = json.loads(p.stdout)
    errors = exceptions(pathlib.Path(prefix+'-host'+str(index)+'-ssh.log'))
    row['ssh_errors'] = errors
    return row


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    hosts = list(pool.map(read, range(2)))
errors = exceptions(pathlib.Path(prefix+'-receipt.log'))
pathlib.Path(prefix+'-diagnosis.json').write_text(json.dumps({'errors':errors,'hosts':hosts}))
compact = {'bs':bs,'error':errors[-1][:65] if errors else '', 'hosts':[]}
for index, row in enumerate(hosts):
    selected = row['diagnostics'][-1] if row['diagnostics'] else {'kind':'','error':''}
    compact['hosts'].append({'i':index,'idle':row['idle'],'unknown':row['unknown'],
                             'ssh':row['ssh_errors'][-1][:60] if row['ssh_errors'] else '',
                             'kind':selected['kind'][:20],'error':selected['error'][:60]})
output = json.dumps(compact,separators=(',',':'))
assert len(output.encode()) <= 500
print(output)
