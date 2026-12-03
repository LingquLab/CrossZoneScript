"""Read private exporter activation and validate the two measured clock segments."""
import collections
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
RUN = ROOT / 'prefill50-20261202-1/baseline-20261203-3'
WORK = RUN / 'fast-export-1'
receipt = json.loads((RUN / 'launch-receipt.json').read_text())
assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == receipt['boot_sha256']
namespace = {'__name__': 'request_window_validation'}
exec(compile(window_source, 'request_windows', 'exec'), namespace)
windows = [namespace['request_windows'](RUN, node) for node in (0, 1)]
result = {'read_only': True, 'kernel_launch': False, 'observed_unix': time.time(), 'request_windows': {'measured_per_node': [len(rows) for rows in windows], 'batches': dict(collections.Counter(row['batch'] for row in windows[0])), 'excluded_seeds': [1710, 1717], 'offset_ranges_ns': {name: [min(row[key] for row in windows[1] if row['batch'] == name for key in ('start_offset_ns', 'end_offset_ns')), max(row[key] for row in windows[1] if row['batch'] == name for key in ('start_offset_ns', 'end_offset_ns'))] for name in ('initial', 'resumed')}, 'max_clock_rtt_ns': max(row['clock_rtt_bound_ns'] for row in windows[1])}, 'private_export_exists': (WORK / 'status.json').is_file()}
(RUN / 'validated-request-windows-1.json').write_text(json.dumps({'node0': windows[0], 'node1': windows[1]}))
if result['private_export_exists']:
    state = json.loads((WORK / 'status.json').read_text())
    snapshot = {key: state[key] for key in ('status', 'pid', 'hook_check', 'profile', 'export_pid', 'exit_code', 'elapsed_export_seconds', 'deadline_hit', 'installed_source_unchanged') if key in state}
    started = state.get('export_started_unix', float('inf'))
    snapshot['elapsed_since_export_start_seconds'] = time.time() - started if started != float('inf') else None
    snapshot['active_hook_receipts'] = [json.loads(p.read_text()) for p in sorted((WORK / 'hook/receipts').glob('*.json')) if p.stat().st_mtime >= started][:4]
    pid = state.get('export_pid')
    if pid:
        try:
            row = Path('/proc', str(pid), 'stat').read_text().rsplit(')', 1)[1].split()
            snapshot['leader'] = {'present': row[0] != 'Z', 'state': row[0], 'start_ticks_match': row[19] == state['export_start_ticks']}
        except OSError:
            snapshot['leader'] = {'present': False}
    snapshot['parser_progress'] = []
    if state.get('profile'):
        profile = Path(state['profile'])
        for path in sorted((profile / 'mindstudio_profiler_log').glob('collection_device_*.log'))[:1]:
            with path.open('rb') as stream:
                stream.seek(max(0, path.stat().st_size - 12000))
                tail = stream.read().decode(errors='replace')
            stages = re.findall(r'([A-Za-z_]+) process data finished, execute time is ([0-9.]+) s', tail)
            snapshot['parser_progress'].append({'file': path.name, 'mtime': path.stat().st_mtime, 'completed_stages': [{'name': name, 'seconds': float(seconds)} for name, seconds in stages[-3:]], 'error_count_in_tail': tail.count('[ERROR]')})
    snapshot['databases'] = state.get('databases', [])[:1]
    if snapshot['databases']:
        path = Path(snapshot['databases'][0]['path'])
        with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            selected = ('TASK', 'COMMUNICATION_OP', 'COMMUNICATION_TASK_INFO', 'COMPUTE_TASK_INFO', 'STRING_IDS', 'ENUM_HCCL_DATA_TYPE')
            snapshot['database_schema'] = {name: [row[1] for row in db.execute('PRAGMA table_info(' + name + ')')] for name in selected if name in tables}
    result['private_export'] = snapshot
output = json.dumps(result)
assert len(output.encode()) < 18000
(RUN / 'analysis-progress-1.json').write_text(output)
print(output)
