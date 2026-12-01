"""Bounded metadata/log inspection; never execute retained workloads."""
import datetime
import json
import os
import pathlib
import re
import time

root = pathlib.Path('/home/ma-user/.cache/tilexr-t3-8bdb02a490d7-751ce57e-03')
deadline = time.monotonic() + 45
interesting = re.compile(r'ccu|direct|dispatch|combine|retry|remote|run|result|summary|report|manifest|config', re.I)
skip = {'.git', 'node_modules', '__pycache__', 'CMakeFiles', 'PROF', 'profiler'}
files = []
scanned = 0
for base, dirs, names in os.walk(root):
    depth = len(pathlib.Path(base).relative_to(root).parts)
    dirs[:] = sorted(d for d in dirs if d not in skip and not d.startswith('PROF_')) if depth < 3 else []
    for name in sorted(names):
        scanned += 1
        p = pathlib.Path(base) / name
        if interesting.search(name) and p.suffix.lower() in {'.py', '.sh', '.json', '.jsonl', '.log', '.txt', '.md', '.out'}:
            files.append(p)
        if scanned >= 3000 or time.monotonic() > deadline:
            break
    if scanned >= 3000 or time.monotonic() > deadline:
        break

records = []
secret = re.compile(r'password|authorization|api[_-]?key|access[_-]?key|secret|bearer', re.I)
markers = re.compile(r'\bccu\b|ccu[_-]|[_-]ccu|\bdirect\b|direct[_-]|[_-]direct|\burma\b|\bPASS\b|\bFAIL\b|\bpassed\b|\bfailed\b|tilexr_\w+_test', re.I)
for p in files[:100]:
    if time.monotonic() > deadline:
        break
    st = p.stat()
    item = {'path': str(p.relative_to(root)), 'bytes': st.st_size,
            'modified_utc': datetime.datetime.fromtimestamp(st.st_mtime, datetime.timezone.utc).isoformat()}
    if st.st_size <= 2_000_000:
        data = p.read_text(encoding='utf-8', errors='replace')
        if p.suffix in {'.py', '.sh'}:
            # Export only operational literals, not complete retained source.
            literals = set()
            for line in data.splitlines():
                if not secret.search(line) and markers.search(line):
                    literals.update(re.findall(r'--[a-zA-Z][\w-]*(?:=[\w,./:-]+)?|tilexr_[\w]+|\bccu\b|\burma\b|\bdirect\b|[\w./-]+\.(?:json|log|out)', line, re.I))
            item['operational_literals'] = sorted(literals)[:70]
        elif p.suffix in {'.log', '.out', '.txt', '.md'}:
            hits = [(n, line) for n, line in enumerate(data.splitlines(), 1)
                    if markers.search(line) and not secret.search(line)]
            item['matching_line_count'] = len(hits)
            item['selected_evidence'] = [{'line': n, 'text': line[:400]} for n, line in (hits[:2] + hits[-2:] if len(hits) > 4 else hits)]
        elif p.suffix == '.json':
            try:
                obj = json.loads(data)
            except ValueError:
                obj = None
            selected = []
            def collect(value, prefix='', level=0):
                if level > 5 or len(selected) >= 35:
                    return
                if isinstance(value, dict):
                    for k, v in value.items():
                        if secret.search(str(k)):
                            continue
                        key = prefix + '.' + str(k)
                        if isinstance(v, (str, int, float, bool, type(None))) and re.search(r'backend|transport|mode|status|passed|exit_code|host|device|commit|case_id|timestamp|ccu|direct', str(k), re.I):
                            if not isinstance(v, str) or (len(v) < 220 and not secret.search(v)):
                                selected.append({'key': key, 'value': v})
                        elif isinstance(v, (dict, list)):
                            collect(v, key, level + 1)
                elif isinstance(value, list):
                    for n, v in enumerate(value[:8]):
                        collect(v, prefix + '[' + str(n) + ']', level + 1)
            collect(obj)
            item['selected_fields'] = selected
    records.append(item)

result = {'read_only': True, 'workloads_launched': False, 'processes_signalled': False,
          'root': str(root), 'root_exists': root.exists(), 'scanned_files': scanned,
          'matching_files': len(files), 'records': records}
assert len(json.dumps(result).encode()) < 59000
print(json.dumps(result))
