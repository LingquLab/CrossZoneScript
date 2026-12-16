"""Read scoped previous evidence, current ownership and six-host availability."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

suffix = int(sys.argv[1])
container = 'deepep_test_zzy' if suffix in (55, 56) else 'deepep_test'
result = dict(host='7.248.102.' + str(suffix), container=container, read_only=True, npu_started=False)

def snapshot(device):
    try:
        p = subprocess.run([shutil.which('npu-smi') or '/usr/local/sbin/npu-smi',
                            'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True,
                           text=True, timeout=10)
        pids = sorted(set(map(int, re.findall(r'Process id\s*:\s*(\d+)', p.stdout))))
        known = p.returncode == 0 and bool(re.search(r'NPU ID\s*:\s*' + str(device) + r'(?:\s|$)', p.stdout))
        return dict(device=device, state=('busy' if pids else 'idle') if known else 'unknown')
    except (OSError, subprocess.TimeoutExpired):
        return dict(device=device, state='unknown')

with ThreadPoolExecutor(max_workers=8) as pool:
    result['devices'] = list(pool.map(snapshot, range(8)))
result['occupancy'] = 'unknown' if any(d['state']=='unknown' for d in result['devices']) else (
    'idle' if all(d['state']=='idle' for d in result['devices']) else 'busy')
owned = []
for path in Path('/proc').iterdir():
    if not path.name.isdigit():
        continue
    try:
        env = dict(v.split(b'=', 1) for v in (path/'environ').read_bytes().split(b'\0') if b'=' in v)
    except OSError:
        continue
    if env.get(b'TILEXR_TEST_RUN_ID') in {b'ep32-4abdd6b8-urma-v1', b'ep32-4abdd6b8-urma-v2',
        b'ep16-4abdd6b8-mapping-v1', b'ep16-4abdd6b8-tilexr-foundation-v1'}:
        owned.append(int(path.name))
result['prior_owned_remaining'] = len(owned)
probe = '''import json,sys
from pathlib import Path
from importlib.metadata import distributions
p={d.metadata['Name'].lower().replace('-','_'):d.version for d in distributions()}
print(json.dumps(dict(python=sys.version.split()[0],executable=sys.executable,
 packages={n:p.get(n) for n in ['torch','torch_npu','numpy','tilexr']},
 device_nodes=[i for i in range(8) if Path('/dev/davinci'+str(i)).exists()],
 sdk_latest=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()),
 sdk_env=Path('/usr/local/Ascend/ascend-toolkit/latest/set_env.sh').is_file())))
'''
p = subprocess.run(['docker','exec','-i',container,'python3','-'], input=probe,
                   capture_output=True,text=True,timeout=20)
result['container_probe_exit'] = p.returncode
if p.returncode == 0:
    result['environment'] = json.loads(p.stdout)
if suffix in range(57, 61):
    diag64 = '__DIAG64__'
    code = 'import base64;exec(base64.b64decode(' + repr(diag64) + '))'
    p = subprocess.run(['docker','exec',container,'/usr/local/python3.12.13/bin/python3',
                        '-c',code,str(suffix-57)],capture_output=True,text=True,timeout=25)
    result['previous_urma_reader_exit'] = p.returncode
    if p.returncode == 0:
        old = json.loads(p.stdout)
        result['previous_urma_v2'] = {k:old[k] for k in ['state','progress_stages','manifest_count',
            'completed_ranks','failure_count','failures','partial_rank_count','startup_record_count'] if k in old}
        result['previous_urma_v2']['error_lines'] = old.get('error_lines', [])[:3] + old.get('error_lines', [])[-3:]
        result['previous_urma_v2']['device_wait_stacks'] = [x[:14] for x in old.get('device_wait_stacks', [])[:2]]
        result['previous_urma_v2']['rank21_errors'] = old.get('rank21_log', [])[-8:]
print(json.dumps(result))
