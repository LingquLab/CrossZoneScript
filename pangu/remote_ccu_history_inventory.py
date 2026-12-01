"""Shallow experiment inventory, bounded selected fields, no test execution."""
import datetime
import json
import os
import pathlib
import re
import time

deadline = time.monotonic() + 45
home = pathlib.Path('/home/ma-user')
related = re.compile(r'tilexr|\bccu\b|ccu[-_]|direct[-_]', re.I)
roots = []
for base in (home / '.cache', home / 'work'):
    if base.is_dir():
        roots.extend(p for p in sorted(base.iterdir()) if related.search(p.name) and p.is_dir() and not p.is_symlink())
out = []
safe_key = re.compile(r'backend|transport|mode|status|pass|success|exit|returncode|host|device|commit|case_id|timestamp|ccu|direct|command|argv|args|enabled|error|correct|valid|binary|start|end|result|name', re.I)
reject = re.compile(r'password|authorization|api[_-]?key|access[_-]?key|secret|bearer', re.I)
perf = re.compile(r'bandwidth|latency|gbps|gb_s|duration|elapsed|median|percentile|throughput|time_us|time_ms', re.I)
for root in roots[:35]:
    record = {'root': str(root), 'metadata': [], 'related_files': []}
    seen = 0
    for base, dirs, names in os.walk(root):
        depth = len(pathlib.Path(base).relative_to(root).parts)
        dirs[:] = sorted(d for d in dirs if d not in {'.git', 'src', 'source', 'build', 'install', 'node_modules', '__pycache__'} and not d.startswith('PROF_')) if depth < 3 else []
        for name in sorted(names):
            seen += 1
            p = pathlib.Path(base) / name
            if related.search(name) and len(record['related_files']) < 16:
                record['related_files'].append(str(p.relative_to(root)))
            if p.suffix == '.json' and re.search(r'manifest|report|result|summary|status|config', name, re.I) and len(record['metadata']) < 5 and p.stat().st_size < 100000:
                try:
                    obj = json.loads(p.read_text(encoding='utf-8'))
                except (ValueError, OSError):
                    continue
                selected = []
                keys = []
                def visit(v, prefix='', depth=0):
                    if depth > 6 or len(selected) >= 50:
                        return
                    if isinstance(v, dict):
                        for k, x in v.items():
                            k = str(k)
                            if reject.search(k) or perf.search(k):
                                continue
                            path = prefix + '.' + k
                            if len(keys) < 55:
                                keys.append(path)
                            if isinstance(x, (dict, list)):
                                visit(x, path, depth + 1)
                            elif safe_key.search(k) and (not isinstance(x, str) or (len(x) < 250 and not reject.search(x))):
                                selected.append({'key': path, 'value': x})
                    elif isinstance(v, list):
                        if all(isinstance(x, (str, int, bool)) for x in v[:20]) and safe_key.search(prefix):
                            values = [x for x in v[:20] if not isinstance(x, str) or (len(x) < 180 and not reject.search(x))]
                            selected.append({'key': prefix, 'value': values})
                        else:
                            for i, x in enumerate(v[:3]):
                                visit(x, prefix + '[' + str(i) + ']', depth + 1)
                visit(obj)
                record['metadata'].append({'path': str(p.relative_to(root)), 'keys': keys, 'selected': selected})
            if seen >= 1000 or time.monotonic() > deadline:
                break
        if seen >= 1000 or time.monotonic() > deadline:
            break
    record['files_scanned'] = seen
    out.append(record)
    if time.monotonic() > deadline:
        break
result = {'read_only': True, 'workloads_launched': False, 'processes_signalled': False,
          'checked_at_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
          'candidate_roots': len(roots), 'experiments': out}
assert len(json.dumps(result).encode()) < 59000
print(json.dumps(result))
