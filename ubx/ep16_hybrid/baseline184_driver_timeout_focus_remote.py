"""Inspect saved QP disassembly and optional type metadata; never execute module code."""
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess

assert socket.gethostname() == 'root-184'
root = Path('/root/ubx-ep16-urma-ccfe74629aad/bs512-full-rdma31.5-6/driver-static-audit')
prior = json.loads((root / 'summary.json').read_text())
assert prior['module_sha256'] == '09809ef2d9a00faf1c4d8419f2eaae7148baa4ef17e4657ef0c7f4a4589821c4'
symbols = {}
for line in (root / 'symbols.txt').read_text().splitlines():
    parts = line.split()
    if len(parts) >= 4 and parts[1] in ('t', 'T', 'w', 'W'):
        symbols[parts[0]] = (int(parts[2], 16), int(parts[3], 16))
result = {'hostname': socket.gethostname(), 'host': 'root@90.90.93.184',
          'read_only': True, 'npu_work_launched': False, 'saved_disassembly_only': True,
          'module_sha256': prior['module_sha256'], 'functions': []}
instruction = re.compile(r'^\s*([0-9a-f]+):\s+((?:[0-9a-f]{2}[ \t]+)+)\s*([a-z][a-z0-9.]*\s.*|ret[q]?\s*)$')
relocation = re.compile(r'^\s*([0-9a-f]+):\s+R_X86_64_\w+\s+(\S+)')
for name in ('roce5_uld_qp_modify', 'roce5_uld_set_qp_attr_ack_to'):
    start, size = symbols[name]
    lines = (root / (name + '.disassembly.txt')).read_text().splitlines()
    rows, calls = [], []
    for line in lines:
        match = instruction.match(line)
        if match and start <= int(match[1], 16) < start + size:
            rows.append((int(match[1], 16), match[3].strip()))
        match = relocation.match(line)
        if match and start <= int(match[1], 16) < start + size:
            if 'PLT32' in line or 'PC32' in line:
                calls.append({'offset': hex(int(match[1], 16) - start), 'symbol': match[2]})
    assert rows, 'no function instructions survived address and byte filtering'
    indices = [i for i, (_, op) in enumerate(rows) if re.search(r'0xc0\(|\$0x1[12]\b', op)]
    snippets = [{'reason': 'entry', 'lines': [hex(address) + ': ' + op for address, op in rows[:8]]}]
    for index in indices[:5]:
        low, high = max(0, index-3), min(len(rows), index+5)
        snippets.append({'reason': 'timeout byte or boundary constant',
                         'lines': [hex(address) + ': ' + op for address, op in rows[low:high]]})
    if name.endswith('set_qp_attr_ack_to'):
        snippets.append({'reason': 'setter body',
                         'lines': [hex(address) + ': ' + op for address, op in rows[8:16]]})
    result['functions'].append({'name': name, 'start': hex(start), 'size': size,
                                'instruction_count': len(rows), 'calls': calls[:20], 'snippets': snippets})
tool = shutil.which('pahole')
result['type_metadata'] = {'pahole_available': bool(tool)}
if tool:
    row = subprocess.run([tool, '-C', 'ib_qp_attr', prior['module_path']],
                         capture_output=True, text=True, timeout=20)
    (root / 'ib_qp_attr.pahole.txt').write_text(row.stdout + row.stderr)
    result['type_metadata']['exit_code'] = row.returncode
    result['type_metadata']['timeout_member'] = [line.strip() for line in row.stdout.splitlines()
                                                if re.search(r'\btimeout\b', line)][:2]
output = json.dumps(result, separators=(',', ':'))
assert len(output.encode()) < 20000
(root / 'timeout-focus-summary.json').write_text(output)
print(output)
