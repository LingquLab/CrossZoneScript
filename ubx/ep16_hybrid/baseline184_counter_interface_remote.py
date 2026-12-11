"""Read saved help and binary string descriptors; never execute an unknown vendor subcommand."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess

assert socket.gethostname() == 'root-184'
root = Path('/root/ubx-ep16-urma-ccfe74629aad/bs512-full-rdma31.5-6/driver-static-audit')
prior = json.loads((root / 'summary.json').read_text())
help_text = (root / 'hiroce5-help.txt').read_text()
assert len(help_text.encode()) < 16000
module = Path(prior['module_path'])
assert hashlib.sha256(module.read_bytes()).hexdigest() == prior['module_sha256']
result = {'hostname': socket.gethostname(), 'host': 'root@90.90.93.184', 'read_only': True,
          'npu_work_launched': False, 'vendor_subcommands_executed': 0,
          'top_level_help': help_text.splitlines()[:80],
          'help_total_lines': len(help_text.splitlines()), 'binaries': []}
tool = shutil.which('strings')
assert tool, 'strings unavailable'
related = re.compile(r'retry|retrans|resend|rnr|nack|nak|out_of_seq|outofseq|duplicate|tclass|counter|statistic', re.I)
for name, path in (('hiroce5', Path('/usr/bin/hiroce5')), ('driver', module)):
    row = subprocess.run([tool, '-n', '5', str(path)], capture_output=True, text=True, timeout=20)
    assert row.returncode == 0 and len(row.stdout.encode()) < 12 * 1024 * 1024
    lines = sorted(set(line for line in row.stdout.splitlines() if related.search(line)))
    (root / (name + '-counter-related-strings.txt')).write_text('\n'.join(lines))
    identifiers = [line for line in lines if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_:-]{4,100}', line)]
    counters = [line for line in identifiers if not re.search(r'^roce5_|^hinic5_|^tclass_', line)]
    result['binaries'].append({'name': name, 'matching_string_count': len(lines),
        'counter_identifiers': counters[:64], 'other_identifiers': [line for line in identifiers if line not in counters][:24],
        'usage_lines': [line[:200] for line in lines if re.search(r'usage|--?stat|--?counter|query.*stat|show.*stat', line, re.I)][:8]})
def read_device_counters(nic):
    row = {'nic': nic.name, 'directories': []}
    for relative in ('hw_counters', 'counters', 'ports/1/hw_counters', 'ports/1/counters'):
        directory = nic / relative
        entry = {'relative_path': relative, 'exists': directory.is_dir(), 'relevant_values': {}, 'unreadable': []}
        if directory.is_dir():
            fields = sorted(directory.iterdir())
            assert len(fields) < 512
            entry['field_count'] = len(fields)
            for field in fields:
                if not re.search(r'retry|retrans|resend|rnr|nak|nack|timeout|seq|drop|discard|err', field.name, re.I):
                    continue
                if not field.is_file():
                    continue
                try:
                    value = field.read_text().strip()
                    assert len(value) < 160
                    entry['relevant_values'][field.name] = int(value) if value.isdecimal() else value
                except OSError as exc:
                    entry['unreadable'].append({'field': field.name, 'errno': exc.errno})
        row['directories'].append(entry)
    return row
with ThreadPoolExecutor(max_workers=8) as pool:
    result['sysfs_counters'] = list(pool.map(read_device_counters, sorted(Path('/sys/class/infiniband').glob('hrn5_*'))))
schemas = {}
for nic in result['sysfs_counters']:
    for entry in nic['directories']:
        schemas.setdefault(entry['relative_path'], set()).update(entry['relevant_values'])
result['counter_columns'] = {relative: sorted(names) for relative, names in schemas.items() if names}
for nic in result['sysfs_counters']:
    for entry in nic['directories']:
        values = entry.pop('relevant_values')
        if entry['relative_path'] in result['counter_columns']:
            entry['values'] = [values.get(name) for name in result['counter_columns'][entry['relative_path']]]
result['counter_scope'] = 'current cumulative values; no failed-run attribution or delta established'
output = json.dumps(result, separators=(',', ':'))
assert len(output.encode()) < 20000
(root / 'counter-interface-summary.json').write_text(output)
print(output)
