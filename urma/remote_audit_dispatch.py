"""读取节点占用、固定版本产物和容器条件，不初始化 NPU。"""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess


def occupancy(device):
    try:
        result = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                                capture_output=True, text=True, timeout=12)
        text = result.stdout
        named = re.search(r'NPU ID\s*:\s*(\d+)', text)
        pids = [int(x) for x in re.findall(r'Process id:\s*(\d+)', text)]
        state = 'unknown'
        if result.returncode == 0 and named and int(named.group(1)) == device:
            if pids:
                state = 'busy'
            elif 'No process in device.' in text:
                state = 'idle'
        return dict(device=device, state=state, process_count=len(pids))
    except (OSError, subprocess.TimeoutExpired):
        return dict(device=device, state='unknown')


QUERY = r'''
import hashlib,json,os,pathlib,shutil,subprocess
report={'devices_ready':all(os.access('/dev/davinci'+str(i),os.R_OK|os.W_OK) for i in range(8)),
        'urma_ready':os.access('/dev/uburma',os.R_OK|os.W_OK),'prepared':[]}
for revision in REVISIONS:
 root=pathlib.Path('/workspace/tilexr-dispatch-86d5-'+revision[:12]);row={'revision':revision,'exists':root.is_dir(),'artifacts':[]}
 for name in ['urma_bench','urma_coalesce_kernel.o']:
  p=root/'build/urma_sgl'/name
  if p.is_file():row['artifacts'].append({'name':name,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
 row['environment_present']=(root/'env.sh').is_file();row['launcher_present']=(root/'run-base.sh').is_file()
 report['prepared'].append(row)
report['versions']={}
for p in [pathlib.Path('/usr/local/Ascend/cann-9.3.0/aarch64-linux/ascend_toolkit_install.info'),pathlib.Path('/usr/local/Ascend/driver/version.info')]:
 if p.is_file():report['versions'][str(p)]=[x for x in p.read_text().splitlines() if x.split('=',1)[0].lower() in ['version','innerversion']]
report['rootinfo_present']=pathlib.Path('/etc/hccl_rootinfo.json').is_file()
report['generator_present']=shutil.which('mindcluster-tools') is not None
print(json.dumps(report))
'''
report = dict(status='OBSERVED', npu_test_run=False, occupancy_checked=True)
report['host_rootinfo_present'] = Path('/etc/hccl_rootinfo.json').is_file()
report['host_generator_present'] = shutil.which('mindcluster-tools') is not None
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    report['devices'] = list(pool.map(occupancy, range(8)))
report['all_idle'] = all(row['state'] == 'idle' for row in report['devices'])
try:
    p = subprocess.run(['docker', 'inspect', 'deepep_test_zzy'], capture_output=True, text=True, timeout=8)
    report['container_running'] = p.returncode == 0 and json.loads(p.stdout)[0]['State']['Running']
    if report['container_running']:
        source = 'REVISIONS=' + repr(CONFIG['revisions']) + '\n' + QUERY
        p = subprocess.run(['docker', 'exec', '-i', 'deepep_test_zzy', 'python3', '-'], input=source,
                           capture_output=True, text=True, timeout=25)
        report['container_query_exit'] = p.returncode
        if p.returncode == 0:
            report['container'] = json.loads(p.stdout)
except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
    report['container_error'] = type(exc).__name__
print(json.dumps(report))
