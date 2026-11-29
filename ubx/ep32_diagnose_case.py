"""Inspect saved smoke evidence without launching or terminating anything."""
import concurrent.futures
import json
import pathlib
import subprocess

REMOTE = r'''
import json,pathlib,re,subprocess
root=pathlib.Path('/root/deepep-ep32-6863d3b1017e')
label='smoke-bs32-native-03'
paths=list(root.glob(label+'-host*-controller.log'))
paths+=list(root.glob('results/'+label+'-host*/rank*/worker.log'))
logs=[]
for path in paths:
 lines=path.read_text(errors='replace').splitlines()
 selected=[line[:500] for line in lines if re.search(r'error|fail|exception|Traceback|Assertion|RuntimeError|timeout|undefined|not found|invalid|denied|unsupported|what\(\)',line,re.I)]
 logs.append({'file':str(path.relative_to(root)),'diagnostics':selected[-6:],'tail':[line[:500] for line in lines[-6:]]})
ps=subprocess.run(['ps','-eo','pid,comm,args'],text=True,capture_output=True,timeout=10)
processes=[line[:500] for line in ps.stdout.splitlines() if str(root) in line]
states=[]
for device in range(16):
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],text=True,capture_output=True,timeout=12)
 states.append({'device':device,'exit':p.returncode,'idle':p.returncode==0 and 'No process in device.' in p.stdout})
print(json.dumps({'log_count':len(logs),'logs':logs[:33],'matching_processes':processes[-12:],'occupancy':states}))
'''


def run(host):
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                        'root@' + host, 'python3 -'], input=REMOTE.encode(),
                       capture_output=True, timeout=220)
    assert p.returncode == 0, (host, p.returncode, p.stderr.decode(errors='replace')[:300])
    return {'host': host, 'evidence': json.loads(p.stdout)}


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    hosts = list(pool.map(run, ['90.90.93.86', '90.90.93.83']))
saved = []
for path in pathlib.Path.cwd().glob('ep32-case-*-ssh.log'):
    saved.append({'file': path.name, 'tail': path.read_text(errors='replace').splitlines()[-12:]})
print(json.dumps({'purpose': 'read saved case evidence and occupancy only; no relaunch',
                  'hosts': hosts, 'ssh_logs': saved}))
