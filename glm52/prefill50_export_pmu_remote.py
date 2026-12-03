"""Inspect bounded PMU implementation excerpts and intermediate database schemas."""
import ast
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
RUN = ROOT / 'prefill50-20261202-1/baseline-20261203-3'
WORK = RUN / 'parallel-export-1'
receipt = json.loads((RUN / 'launch-receipt.json').read_text())
assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == receipt['boot_sha256']
proof = json.loads((WORK / 'stack-probe-1.json').read_text())


def frames(value):
    if isinstance(value, dict):
        if 'filename' in value and 'name' in value:
            yield value
        for child in value.values():
            yield from frames(child)
    elif isinstance(value, list):
        for child in value:
            yield from frames(child)


result = {'read_only': True, 'kernel_launch': False, 'observed_unix': time.time(), 'pmu_methods': [], 'source_paths': [], 'databases': []}
sources = set()
for row in proof['stacks']:
    path = WORK / ('stack-probe-1-' + str(row['pid']) + '.stdout')
    if row['exit'] == 0 and path.exists():
        for frame in frames(json.loads(path.read_text())):
            source = Path(frame['filename'])
            if source.name in ('pmu_calculator.py', 'chip6_pmu_calculator.py'):
                item = {'path': str(source), 'source_exists': source.is_file(), 'pyc_exists': source.with_suffix('.pyc').is_file()}
                if item not in result['source_paths']:
                    result['source_paths'].append(item)
                if source.is_file():
                    sources.add(source)
for source in sorted(sources):
    code = source.read_text()
    parsed = ast.parse(code)
    for node in ast.walk(parsed):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in ('_get_current_freq', '_calculate_total_time_for_mix', 'calculate_mix_pmu_list'):
            lines = code.splitlines()
            start = node.lineno - 1
            result['pmu_methods'].append({'path': str(source), 'sha256': hashlib.sha256(code.encode()).hexdigest(), 'method': node.name, 'start_line': node.lineno, 'end_line': node.end_lineno, 'excerpt': lines[start:min(start + 8, node.end_lineno)]})
state = json.loads((WORK / 'status.json').read_text())
first = WORK / next(iter(state['profiles']))
directories = [first / 'host/sqlite', *first.glob('device_*/sqlite')]
for directory in directories:
    if not directory.is_dir():
        continue
    for path in sorted(directory.glob('*.db'))[:35]:
        if path.stat().st_size == 0:
            continue
        item = {'path': str(path), 'bytes': path.stat().st_size}
        try:
            with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2) as db:
                names = [x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
                selected = [name for name in names if re.search('task|hccl|op|model|freq|stream|hash|string|step', name, re.I)]
                item['table_count'] = len(names)
                item['table_names'] = names[:25]
                item['tables'] = {name: [x[1] for x in db.execute('PRAGMA table_info("' + name.replace('"', '""') + '")')][:50] for name in selected[:8]}
        except sqlite3.DatabaseError as error:
            item['error_class'] = type(error).__name__
        if len(json.dumps(result).encode()) + len(json.dumps(item).encode()) > 19500:
            item.pop('tables', None)
            item['schema_omitted_for_budget'] = True
        result['databases'].append(item)
output = json.dumps(result)
assert len(output.encode()) < 23000
(WORK / 'pmu-inspect-1.json').write_text(output)
print(output)
