"""只读核对 ArcVexa 部署回执、宿主依赖和设备占用，为绿区 16p/24p dispatch 准备证据。"""
import argparse
import concurrent.futures
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess

SESSION = '8da52234-c88f-451d-95a1-fa33a978690b'
REMOTE = r'''
import concurrent.futures,importlib.metadata,json,os,pathlib,re,socket,subprocess,sys
root=pathlib.Path('/home/c00996840/ai/ArcVexa')
e={'hostname':socket.gethostname(),'boot_id':pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
 'python':sys.executable,'python_version':sys.version.split()[0],'root_exists':root.is_dir()}
for name in ('.arcvexa/deployed-commit','.arcvexa/source-archive-sha256'):
 p=root/name;e[name]=p.read_text().strip()[:100] if p.is_file() else None
e['mc2_entry_present']=(root/'workloads/mc2/api.py').is_file()
parent=root.parent
while not parent.exists():parent=parent.parent
e['existing_parent']=str(parent);e['parent_writable']=os.access(parent,os.W_OK)
try:e['sudo_available']=subprocess.run(['sudo','-n','true'],capture_output=True,timeout=4).returncode==0
except (OSError,subprocess.TimeoutExpired):e['sudo_available']=False
e['packages']={}
for name in ('torch','torch-npu','numpy'):
 try:e['packages'][name]=importlib.metadata.version(name)
 except importlib.metadata.PackageNotFoundError:e['packages'][name]=None
ascend=pathlib.Path('/usr/local/Ascend')
e['toolkits']=[{'path':str(p),'resolved':str(p.resolve())} for p in sorted(ascend.iterdir()) if p.name.startswith('cann') or p.name=='ascend-toolkit'] if ascend.is_dir() else []
def device(i):
 try:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=7)
  text=p.stdout;pids=sorted(set(map(int,re.findall(r'(?:Process\s+id|PID)\s*:\s*(\d+)',text,re.I))))
  empty=bool(re.search(r'No running processes|Process\s+(?:count|num(?:ber)?)\s*:\s*0\b',text,re.I))
  state='busy' if p.returncode==0 and pids else 'idle' if p.returncode==0 and empty else 'unknown'
  raw=text if len(text)<1800 else text[:900]+'\n[bounded]\n'+text[-900:]
  return {'device':i,'state':state,'exit_code':p.returncode,'pids':pids,'raw':raw}
 except (OSError,subprocess.TimeoutExpired) as x:return {'device':i,'state':'unknown','error':type(x).__name__}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:e['devices']=list(pool.map(device,range(8)))
try:
 p=subprocess.run(['ip','-j','-4','addr','show'],capture_output=True,text=True,timeout=5)
 e['interfaces']=[{'name':i.get('ifname'),'ipv4':[a.get('local') for a in i.get('addr_info',[])]} for i in json.loads(p.stdout)] if p.returncode==0 else []
except (OSError,ValueError,subprocess.TimeoutExpired):e['interfaces']=[]
print(json.dumps(e))
'''


def host_check(host):
    try:
        p = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', host,
                            'python3 -'], input=REMOTE.encode(), capture_output=True, timeout=40)
        return {'host': host, 'exit_code': p.returncode,
                'evidence': json.loads(p.stdout) if p.returncode == 0 else None,
                'error_tail': p.stderr.decode('utf-8', 'replace')[-1000:]}
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        return {'host': host, 'error': type(e).__name__}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数文件；无额外参数')
    parser.parse_args()
    state = next((p for p in Path(__file__).resolve().parents if p.name == SESSION and p.parent.name == '.state'), None)
    prior = {}
    if state is not None:
        db = state / 'bridge.sqlite3'
        if db.is_file():
            with sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=5) as conn:
                rows = conn.execute('SELECT task_id,iteration,state FROM tasks WHERE task_id IN (?,?,?)',
                                    ('pangu-arcvexa-install-local','pangu-transport-ping','pangu-transport-ping-check-4')).fetchall()
            prior['task_states'] = [{'task_id':a,'iteration':b,'state':c} for a,b,c in rows]
        receipt = state / 'runs/pangu-arcvexa-install-local/1/execution/execution.json'
        prior['install_execution_receipt_exists'] = receipt.is_file()
    package = Path('D:/cross_zone/ArcVexa-staging/1003a6212d0445e991863caf7984d6c02bb4f974')
    saved = package / 'deployment-result.json'
    if saved.is_file():
        obj = json.loads(saved.read_text(encoding='utf-8'))
        prior['deployment_result'] = obj
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        hosts = list(pool.map(host_check, ('ma-0','ma-1','ma-2')))
    result = {'read_only': True, 'workloads_launched': False, 'processes_signalled': False,
              'checked_at_utc': datetime.now(timezone.utc).isoformat(), 'prior': prior, 'hosts': hosts}
    assert len(json.dumps(result).encode()) < 60000, 'Readiness evidence exceeds export budget'
    print(json.dumps(result))


if __name__ == '__main__':
    main()
