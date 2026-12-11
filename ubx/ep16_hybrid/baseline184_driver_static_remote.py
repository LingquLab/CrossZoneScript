"""Read installed module metadata and disassemble only named QP functions; no settings are changed."""
import gzip
import hashlib
import json
import lzma
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile


def run(argv, timeout=20):
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)


assert socket.gethostname() == 'root-184'
evidence = Path('/root/ubx-ep16-urma-ccfe74629aad/bs512-full-rdma31.5-6/driver-static-audit')
evidence.mkdir(exist_ok=True)
info = run(['modinfo', '-n', 'hiroce5'])
assert info.returncode == 0
module = Path(info.stdout.strip())
assert module.is_file() and module.stat().st_size < 64 * 1024 * 1024
raw = module.read_bytes()
if module.suffix == '.xz':
    raw = lzma.decompress(raw)
elif module.suffix == '.gz':
    raw = gzip.decompress(raw)
assert raw[:4] == b'\x7fELF', 'unsupported module encoding'
assert len(raw) < 128 * 1024 * 1024
result = {'host': 'root@90.90.93.184', 'hostname': socket.gethostname(), 'read_only': True,
          'npu_work_launched': False, 'module_path': str(module),
          'module_sha256': hashlib.sha256(raw).hexdigest(), 'evidence': str(evidence)}
result['module_metadata'] = {}
for field in ('version', 'srcversion', 'vermagic'):
    row = run(['modinfo', '-F', field, 'hiroce5'])
    result['module_metadata'][field] = row.stdout.strip()[:200] if row.returncode == 0 else None
with tempfile.TemporaryDirectory(prefix='ep16-driver-readonly-') as directory:
    unpacked = Path(directory) / 'hiroce5.ko'
    unpacked.write_bytes(raw)
    nm, objdump = shutil.which('nm'), shutil.which('objdump')
    result['tools'] = {'nm': bool(nm), 'objdump': bool(objdump)}
    symbols = run([nm, '-P', str(unpacked)]) if nm else None
    assert symbols is None or len(symbols.stdout) < 8 * 1024 * 1024
    names = {}
    if symbols is not None:
        (evidence / 'symbols.txt').write_text(symbols.stdout)
        result['nm_exit_code'] = symbols.returncode
        for line in symbols.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2:
                names[parts[0]] = parts[1]
    selected = [name for name in sorted(names)
                if re.search(r'roce5_.*(qp_modify|modify_qp|query_qp|query_set_attr|set_opt_field|ack_to)', name)]
    result['qp_symbols'] = [{'name': name, 'type': names[name]} for name in selected[:32]]
    result['functions'] = []
    targets = ('roce5_uld_qp_modify', 'roce5_uld_set_qp_attr_ack_to',
               'roce5_set_opt_field', 'roce5_query_set_attr')
    for name in targets:
        if not objdump or name not in names:
            continue
        row = run([objdump, '-dr', '--disassemble=' + name, str(unpacked)], timeout=25)
        assert len(row.stdout) < 2 * 1024 * 1024
        path = evidence / (name + '.disassembly.txt')
        path.write_text(row.stdout)
        lines = row.stdout.splitlines()
        instructions = [line.strip() for line in lines if re.match(r'\s*[0-9a-f]+:', line)]
        calls = [line.strip()[:200] for line in lines
                 if re.search(r'\b(bl|call|R_AARCH64_CALL26|R_X86_64_PLT32)\b', line)]
        constants = [i for i, line in enumerate(instructions)
                     if re.search(r'#0x12\b|\$0x12\b|#18\b', line)]
        snippets = [instructions[max(0, i-2):i+3] for i in constants[:2]]
        if not snippets and name == 'roce5_uld_qp_modify' and len(instructions) <= 8:
            snippets = [instructions]
        result['functions'].append({'name': name, 'exit_code': row.returncode,
            'instruction_count': len(instructions), 'calls': calls[:12],
            'constant18_matches': len(constants), 'snippets': snippets})
output = json.dumps(result, separators=(',', ':'))
assert len(output.encode()) < 20000
(evidence / 'summary.json').write_text(output)
print(output)
