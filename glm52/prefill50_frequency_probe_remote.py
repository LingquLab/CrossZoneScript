"""Compare a lookup candidate against the installed implementation using CPU fixtures."""
import ast
import hashlib
import json
import math
from pathlib import Path
import random
import time
from types import SimpleNamespace

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
RUN = ROOT / 'prefill50-20261202-1/baseline-20261203-3'
analysis = Path('/usr/local/Ascend/cann-9.2.2/tools/profiler/profiler_tool/analysis')
source_path = analysis / 'mscalculate/aic/pmu_calculator.py'
receipt = json.loads((RUN / 'launch-receipt.json').read_text())
assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == receipt['boot_sha256']
code = source_path.read_text()
assert hashlib.sha256(code.encode()).hexdigest() == '22f9f02c7d86a09a9f669248e090097fa849f8d41f444d15a3155eb453834be1'
node = next(n for n in ast.walk(ast.parse(code)) if isinstance(n, ast.FunctionDef) and n.name == '_get_current_freq')
namespace = {}
exec(compile(ast.Module(body=[node], type_ignores=[]), str(source_path), 'exec'), namespace)
original = namespace['_get_current_freq']
candidate_namespace = {}
exec(compile(candidate_source, 'candidate_frequency_lookup', 'exec'), candidate_namespace)
candidate = candidate_namespace['indexed_frequency']
randomizer = random.Random(20261203)
cases = 0
histories = [[], [(2, 0)], [(1, 100), (1, 200), (2, 0), (9, 300)], [(3, 10), (1, 20)], [(float('nan'), 20), (5, 40)]]
histories.extend(sorted((randomizer.randint(0, 10000), randomizer.choice([0, 800, 1200, 1500])) for _ in range(randomizer.randint(0, 1000))) for _ in range(40))
for history in histories:
    for default in (0, 1200000000):
        obj = SimpleNamespace(freq_data=history, _freq=default)
        queries = [-math.inf, -1, 0, 1, 1.5, 2, 3, 5, 9, 10, math.inf, math.nan]
        queries.extend(pair[0] for pair in history)
        queries.extend(randomizer.uniform(-1, 10001) for _ in range(100))
        for query in queries:
            assert candidate(obj, query, original) == original(obj, query)
            cases += 1
obj = SimpleNamespace(freq_data=[(i, 1200 + i % 2) for i in range(20000)], _freq=1200000000)
queries = [randomizer.randint(0, 22000) for _ in range(2000)]
started = time.perf_counter()
expected = [original(obj, query) for query in queries]
original_seconds = time.perf_counter() - started
started = time.perf_counter()
actual = [candidate(obj, query, original) for query in queries]
candidate_seconds = time.perf_counter() - started
assert actual == expected
writers = []
source_files = sorted((analysis / 'mscalculate').rglob('*.py'))
for path in source_files[:250]:
    tree = ast.parse(path.read_text())
    def visit(node, context):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            context = context + [node.name]
        if isinstance(node, ast.Attribute) and node.attr == 'freq_data' and isinstance(node.ctx, ast.Store):
            writers.append({'file': str(path.relative_to(analysis)), 'context': '.'.join(context), 'line': node.lineno, 'kind': 'assignment'})
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == 'freq_data' and isinstance(node.ctx, ast.Store):
            writers.append({'file': str(path.relative_to(analysis)), 'context': '.'.join(context), 'line': node.lineno, 'kind': 'item_assignment'})
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Attribute) and node.func.value.attr == 'freq_data' and node.func.attr in ('append', 'extend', 'sort', 'reverse', 'clear', 'insert', 'pop', 'remove'):
            writers.append({'file': str(path.relative_to(analysis)), 'context': '.'.join(context), 'line': node.lineno, 'kind': node.func.attr})
        for child in ast.iter_child_nodes(node):
            visit(child, context)
    visit(tree, [])
result = {'status': 'PASS', 'kernel_launch': False, 'installed_analyzer_unchanged': True, 'exporters_restarted': False, 'original_text_sha256': hashlib.sha256(code.encode()).hexdigest(), 'candidate_sha256': hashlib.sha256(candidate_source.encode()).hexdigest(), 'equivalence_cases': cases + len(queries), 'synthetic_original_seconds': original_seconds, 'synthetic_candidate_seconds': candidate_seconds, 'synthetic_speedup': original_seconds / candidate_seconds, 'scope': 'CPU fixture only; no end-to-end export speedup claimed', 'frequency_history_writers': writers[:30], 'writer_count': len(writers)}
result['source_scan'] = {'files_scanned': min(250, len(source_files)), 'limit_hit': len(source_files) > 250}
output = json.dumps(result)
assert len(output.encode()) < 12000
(RUN / 'frequency-probe-1.json').write_text(output)
print(output)
