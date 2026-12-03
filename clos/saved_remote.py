"""返回本会话已保存的结构化结果，禁止读任意文件或重新执行用例。"""
import base64
import json
from pathlib import Path
import re
import subprocess
import sys

args = json.loads(base64.urlsafe_b64decode(sys.argv[1]))
assert re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', args['target_run_id'])
root = Path('/home/c00996840/ai/TileXR/validation/c9791fa9-c47b-4bfc-85f4-4493217b2fbe') / args['target_run_id']
result = json.loads((root / 'result.json').read_text())
if args.get('final_resource_check', False):
    result = {'root': str(root), 'requested_matrix_complete': result.get('requested_matrix_complete', False),
              'final_devices': [], 'owned_rank_processes': []}
    matrix = json.loads((root / 'result.json').read_text())
    owned_pids = []
    for functional in matrix.get('functional', []):
        for case in functional.get('cases', []):
            owned_pids.extend(case.get('rank_pids', []))
    if owned_pids:
        check = subprocess.run(['ps', '-p', ','.join(map(str, owned_pids)), '-o', 'pid=,ppid=,user=,comm=,etime='], capture_output=True, timeout=10)
        result['owned_rank_processes'] = check.stdout.decode(errors='replace').splitlines()
    for device in [7, 11, 14, 15]:
        check = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True, timeout=10)
        text = check.stdout.decode(errors='replace')
        pids = re.findall(r'Process id\s*:\s*(\d+)', text, re.I)
        idle = check.returncode == 0 and not pids and ('No process in device' in text or re.search(r'NPU ID\s*:\s*' + str(device) + r'\b', text))
        processes = []
        for pid in pids[:8]:
            ps = subprocess.run(['ps', '-p', pid, '-o', 'pid=,ppid=,user=,comm=,etime='], capture_output=True, timeout=5)
            processes.extend(ps.stdout.decode(errors='replace').splitlines())
        result['final_devices'].append({'device': device, 'state': 'idle' if idle else 'busy_or_unknown',
                                         'probe_exit': check.returncode, 'processes': processes})
    (root / 'final-resource-check.json').write_text(json.dumps(result, indent=2))
result['first_compiler_errors'] = []
for path in sorted(root.glob('p2p-*.log')):
    lines = path.read_text(errors='replace').splitlines()
    errors = [{'line': index + 1, 'message': line[:1200]} for index, line in enumerate(lines) if 'error:' in line]
    if errors:
        result['first_compiler_errors'].append({'log': path.name, 'errors': errors[:8]})
assert len(json.dumps(result).encode()) <= 55000
print('CZ_CLOS_RESULT ' + json.dumps(result), flush=True)
