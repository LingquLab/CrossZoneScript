"""直接返回本次 HCCL 保存记录的状态字段及有界表格结果，不重新执行测试。"""
import base64
import json
from pathlib import Path
import re
import sys

args = json.loads(base64.urlsafe_b64decode(sys.argv[1]))
root = Path('/home/c00996840/ai/TileXR/validation/c9791fa9-c47b-4bfc-85f4-4493217b2fbe/qualification-1415-connect120-once')
saved = json.loads((root / 'result.json').read_text())
allowed = ['status', 'devices', 'mode', 'workload_started', 'cleanup_unconfirmed', 'mapping_exit',
           'mapping_evidence', 'exit_code', 'success_rows', 'reason', 'error_type', 'post_occupancy']
result = {key: saved[key] for key in allowed if key in saved}
log = (root / 'hccl.log').read_text(errors='replace') if (root / 'hccl.log').exists() else ''
result['table_rows'] = [line[:500] for line in log.splitlines() if line.lstrip().startswith('|')][-12:]
result['correctness_lines'] = saved.get('correctness_lines', [])[:12]
result['log_bytes'] = len(log.encode())
if len(log.encode()) <= 2048:
    result['short_cli_output'] = log
hccl = Path('/usr/local/Ascend/cann-9.2.T101/tools/hccl_test')
result['installed_source_files'] = []
result['check_source_evidence'] = []
for path in hccl.rglob('*'):
    if not path.is_file() or path.suffix not in ['.cpp', '.cc', '.c', '.h', '.hpp', '.md']:
        continue
    result['installed_source_files'].append(str(path))
    if path.stat().st_size > 1024 * 1024:
        continue
    lines = path.read_text(errors='replace').splitlines()
    hits = [index for index, line in enumerate(lines) if 'MPI_Allreduce' in line or 'MPI_Reduce' in line]
    for index in hits[:2]:
        result['check_source_evidence'].append({'path': str(path), 'line': index + 1,
            'snippet': '\n'.join(lines[max(0, index-3):index+5])})
result['installed_source_files'] = result['installed_source_files'][:30]
result['check_source_evidence'] = result['check_source_evidence'][:4]
print('CZ_CLOS_RESULT ' + json.dumps(result), flush=True)
