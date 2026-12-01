"""Preserve attribution structure and bounded CCU baseline outcome evidence."""
import json
import pathlib
import re
import socket
import sys

alias = sys.argv[1]
result = {'alias': alias, 'hostname': socket.gethostname(),
          'boot_id': pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip()}
if alias == 'ma-2':
    root = pathlib.Path('/home/ma-user/work/ccu-relay-r2-52cdfd3d-fp8-2/hccl-baseline-45-ccu-ms')
    allowed = re.compile(r'^(hostname|host|alias|node|boot_id|devices|device_ids|ranks|rank|local_ranks|mode|backend|transport|status|stage|success|passed|all_success|exit_code|returncode|error|reason|failure_detail|cleanup_confirmed|all_cleanup_confirmed|cleanup_unconfirmed|native_launches|started_at|ended_at|timestamp|name|type|op|algorithm|validation|correctness|errors|data_errors|result|execution|cases|baseline|runs|prior_baseline|qualification|environment|prior_qualification|receipt|command|argv|args)$', re.I)
    forbidden = re.compile(r'password|authorization|api[_-]?key|access[_-]?key|secret|bearer', re.I)
    def select(v, depth=0):
        if depth > 8:
            return None
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                if forbidden.search(k):
                    continue
                if isinstance(x, (dict, list)):
                    child = select(x, depth + 1)
                    if child not in ({}, [], None):
                        out[k] = child
                elif allowed.fullmatch(k) and (not isinstance(x, str) or (len(x) < 500 and not forbidden.search(x))):
                    out[k] = x
            return out
        if isinstance(v, list):
            return [select(x, depth + 1) if isinstance(x, (dict, list)) else x for x in v[:20]
                    if not isinstance(x, str) or (len(x) < 300 and not forbidden.search(x))]
        return v
    files = []
    for p in sorted(root.rglob('*')):
        if not p.is_file() or p.is_symlink() or len(files) >= 24:
            continue
        item = {'path': str(p.relative_to(root)), 'bytes': p.stat().st_size}
        if p.suffix == '.json' and p.stat().st_size < 250000:
            try:
                item['selected'] = select(json.loads(p.read_text(encoding='utf-8')))
            except (ValueError, OSError):
                pass
        elif p.suffix in {'.log', '.out', '.txt'} and p.stat().st_size < 1000000:
            hits = []
            for n, line in enumerate(p.read_text(encoding='utf-8', errors='replace').splitlines(), 1):
                if re.search(r'ccu|correct|validat|error|fail|success|pass|HCCL_OP_EXPANSION_MODE', line, re.I) and not forbidden.search(line):
                    # Keep mode/correctness facts; suppress benchmark rows.
                    if not re.search(r'GB/s|bandwidth|algbw|busbw', line, re.I):
                        hits.append({'line': n, 'text': line[:350]})
            item['matching_lines'] = len(hits)
            item['evidence'] = hits[:3] + hits[-3:] if len(hits) > 6 else hits
        files.append(item)
    result['qualification_root'] = str(root)
    result['files'] = files
assert len(json.dumps(result).encode()) < 18000
print(json.dumps(result))
