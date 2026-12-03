"""直接返回本次 HCCL 保存记录的状态字段及有界表格结果，不重新执行测试。"""
import base64
import json
from pathlib import Path
import re
import sys

args = json.loads(base64.urlsafe_b64decode(sys.argv[1]))
root = Path('/home/c00996840/ai/TileXR/validation/c9791fa9-c47b-4bfc-85f4-4493217b2fbe/qualification-1415-once')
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
print('CZ_CLOS_RESULT ' + json.dumps(result), flush=True)
