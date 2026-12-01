"""Inspect bounded experiment receipts and CCU log evidence; never run tests."""
import datetime
import json
import os
import pathlib
import re
import socket
import sys
import time

alias = sys.argv[1]
deadline = time.monotonic() + 45
home = pathlib.Path('/home/ma-user')
related = re.compile(r'tilexr|ccu|direct', re.I)
roots = []
for base in ([home / '.cache', home / 'work'] if alias == 'ma-0' else [home / '.cache']):
    if base.is_dir():
        roots.extend(p for p in sorted(base.iterdir()) if related.search(p.name) and p.is_dir() and not p.is_symlink())
skip = {'.git', 'src', 'source', 'build', 'install', 'node_modules', '__pycache__',
        'CMakeFiles', 'FRAMEWORK', 'ASCEND_PROFILER_OUTPUT', 'mindstudio_profiler_output', 'device_0'}
allow = re.compile(r'^(hostname|host|alias|node|node_rank|boot_id|mode|backend|transport|status|stage|success|all_success|passed|pass|validation|correctness|cleanup_confirmed|all_cleanup_confirmed|cleanup_unconfirmed|exit_code|returncode|error|failure_reason|failure_detail|exception_class|candidate_commit|source_commit|commit|devices|device_ids|local_ranks|ranks|native_launches|npu_test_started|device_work_launched|ccu_enabled|ccu_send|bytes_sent|payload_bytes|operation|op|name|type|timestamp|started_at|completed|receipt)$', re.I)
secret = re.compile(r'password|authorization|api[_-]?key|access[_-]?key|secret|bearer', re.I)
evidence = re.compile(r'\bccu\b|ccu[_-]|[_-]ccu|direct[_-]ccu|HcclCcu|CcuTask|CcuMission', re.I)
records = []
inventories = []
for root in roots[:24]:
    count = 0
    inventory = {'root': str(root), 'storage': 'shared-work' if root.parent == home / 'work' else 'host-cache', 'files_scanned': 0}
    for base, dirs, names in os.walk(root):
        depth = len(pathlib.Path(base).relative_to(root).parts)
        dirs[:] = sorted(d for d in dirs if d not in skip and not re.match(r'PROF_|prof|device_\d|host$|analyze|sqlite', d, re.I)) if depth < 5 else []
        for name in sorted(names, key=lambda s: (not bool(re.search(r'receipt|result|report|manifest|summary', s)), s)):
            count += 1
            p = pathlib.Path(base) / name
            if p.is_symlink():
                continue
            if p.suffix == '.json' and p.stat().st_size <= 500000 and not re.search(r'rootinfo|routes|topology|compile_commands|CMake', name, re.I):
                try:
                    obj = json.loads(p.read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    continue
                fields = {}
                def visit(v, level=0):
                    if level > 9:
                        return
                    if isinstance(v, dict):
                        for k, x in v.items():
                            k = str(k)
                            if secret.search(k):
                                continue
                            if isinstance(x, (dict, list)):
                                if allow.fullmatch(k) and isinstance(x, list) and len(x) <= 16 and all(isinstance(z, (int, str)) for z in x):
                                    fields.setdefault(k, []).append(x)
                                else:
                                    visit(x, level + 1)
                            elif allow.fullmatch(k) and (not isinstance(x, str) or (len(x) < 240 and not secret.search(x))):
                                values = fields.setdefault(k, [])
                                if x not in values and len(values) < 6:
                                    values.append(x)
                    elif isinstance(v, list):
                        for x in v[:32]:
                            visit(x, level + 1)
                visit(obj)
                if fields and len(records) < 120:
                    records.append({'path': str(p), 'storage': inventory['storage'], 'fields': fields})
            elif p.suffix in {'.log', '.out', '.jsonl'} and re.search(r'ccu|direct|rank|run|stdout', name, re.I) and p.stat().st_size < 500000:
                hits = []
                for n, line in enumerate(p.read_text(encoding='utf-8', errors='replace').splitlines(), 1):
                    if evidence.search(line) and not secret.search(line):
                        hits.append({'line': n, 'text': line[:280]})
                if hits and len(records) < 120:
                    records.append({'path': str(p), 'storage': inventory['storage'], 'ccu_log_matches': len(hits), 'evidence': hits[:2] + hits[-2:] if len(hits) > 4 else hits})
            if count >= 2500 or time.monotonic() > deadline:
                break
        if count >= 2500 or time.monotonic() > deadline:
            break
    inventory['files_scanned'] = count
    inventory['bounded'] = count >= 2500 or time.monotonic() > deadline
    inventories.append(inventory)
    if time.monotonic() > deadline:
        break

# Preserve CCU-specific records first; metadata presence alone is not execution proof.
records.sort(key=lambda r: (not bool(evidence.search(json.dumps(r))), r['path']))
result = {'queried_alias': alias, 'queried_hostname': socket.gethostname(),
          'checked_at_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
          'roots': inventories, 'records': [], 'omitted_records': 0}
for item in records:
    result['records'].append(item)
    if len(json.dumps(result).encode()) > 19000:
        result['records'].pop()
        result['omitted_records'] += 1
print(json.dumps(result))
