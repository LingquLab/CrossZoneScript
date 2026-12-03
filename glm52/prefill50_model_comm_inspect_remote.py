"""Inspect installed communication entry points without importing Torch or initializing devices."""
import ast
import hashlib
import json
from pathlib import Path
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
RUN = ROOT / 'prefill50-20261202-1/baseline-20261203-3'
receipt = json.loads((RUN / 'launch-receipt.json').read_text())
assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == receipt['boot_sha256']
site = ROOT / 'env/lib/python3.11/site-packages'
assert site.is_dir()
paths = []
for relative in ('vllm_ascend/distributed', 'vllm/distributed/device_communicators'):
    directory = site / relative
    assert directory.is_dir()
    paths.extend(sorted(directory.rglob('*.py')))
assert len(paths) < 150
result = []
for path in paths:
    text = path.read_text()
    if not any(word in text for word in ('all_gather', 'allgather')):
        continue
    tree = ast.parse(text)
    methods = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name not in ('all_gather', 'all_gather_into_tensor', '_all_gather', 'allgather'):
            continue
        methods.append({'method': node.name, 'line': node.lineno, 'arguments': ast.unparse(node.args), 'called_functions': sorted({ast.unparse(call.func) for call in ast.walk(node) if isinstance(call, ast.Call)})[:24], 'conditions': [ast.unparse(branch.test)[:200] for branch in ast.walk(node) if isinstance(branch, ast.If)][:10]})
    if methods:
        result.append({'file': str(path.relative_to(site)), 'source_text_sha256': hashlib.sha256(text.encode()).hexdigest(), 'methods': methods})
constants = []
for path in paths:
    text = path.read_text()
    lines = text.splitlines()
    hits = [index for index, line in enumerate(lines) if any(word in line for word in ('HCCL_OP_EXPANSION_MODE', 'set_hccl_op_expansion_mode', 'float8_e4m3', 'is_current_stream_capturing'))]
    for index in hits[:2]:
        start = max(0, index - 1)
        constants.append({'file': str(path.relative_to(site)), 'line': start + 1, 'lines': lines[start:min(len(lines), start + 5)]})
    if len(constants) >= 8:
        break
assert len(result) <= 16
output = json.dumps({'read_only': True, 'kernel_launch': False, 'installed_sources_unchanged': True, 'observed_unix': time.time(), 'scope': 'static installed communication entry points; dynamic model routing unverified', 'python_files_scanned': len(paths), 'communication_methods': result, 'mode_and_capture_excerpts': constants[:8]})
assert len(output.encode()) < 24000
print(output)
