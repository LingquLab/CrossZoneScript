"""Locate retained HCCL qualification metadata and tools on the assigned runtime host, read-only."""
import hashlib
import json
import pathlib
import shutil
import socket

home = pathlib.Path.home()
toolkit = pathlib.Path('/usr/local/Ascend/ascend-toolkit/latest')
roots = [home / 'tilexr-validation', home / 'work/tilexr-validation',
         home / 'work/tilexr_moonep_validation']
allowed = {'status', 'passed', 'success', 'devices', 'device_ids', 'mode', 'hostname',
           'host', 'hosts', 'container', 'pod', 'cann', 'cann_version', 'driver', 'driver_version',
           'firmware', 'soc', 'rank_size', 'world_size', 'accelerator_mode', 'revision',
           'tool_version', 'build', 'sha256', 'environment', 'machine', 'topology'}


def select(value):
    if isinstance(value, dict):
        return {key: select(child) for key, child in value.items() if key.lower() in allowed}
    if isinstance(value, list):
        return [select(child) for child in value[:16]]
    return value[:300] if isinstance(value, str) else value


records = []
for root in roots:
    if not root.exists():
        continue
    matches = list(root.glob('*/hccl-result.json')) + list(root.glob('*/hccl_qualification.json'))
    if root.name == 'tilexr_moonep_validation':
        matches += list(root.glob('*/*/hccl-result.json'))
    for path in sorted(set(matches))[:16]:
        if path.stat().st_size <= 262144:
            value = json.loads(path.read_text())
            records.append({'path': str(path), 'evidence': select(value)})
candidates = [toolkit / 'tools/hccl_test', toolkit / 'hccl_test',
              home / 'work/hccl_test', home / 'work/hccl-test', home / 'hccl_test']
binaries = []
if shutil.which('all_reduce_test'):
    binaries.append(pathlib.Path(shutil.which('all_reduce_test')))
for root in candidates:
    for relative in ('all_reduce_test', 'bin/all_reduce_test', 'build/all_reduce_test', 'build/bin/all_reduce_test'):
        path = root / relative
        if path.is_file():
            binaries.append(path)
binary_metadata = []
for path in sorted(set(binaries)):
    binary_metadata.append({'path': str(path), 'bytes': path.stat().st_size,
        'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
versions = {}
for name, path in [('driver', pathlib.Path('/usr/local/Ascend/driver/version.info')),
                   ('compiler', toolkit / 'compiler/version.info')]:
    if path.is_file():
        versions[name] = [line for line in path.read_text().splitlines()
                          if line.startswith(('Version=', 'ascendhal_version=', 'tsfw_version=', 'package_version='))]
print(json.dumps({'read_only': True, 'hostname': socket.gethostname(),
    'versions': versions, 'toolkit': str(toolkit.resolve()),
    'qualification_search_roots': [{'path': str(root), 'exists': root.exists()} for root in roots],
    'qualification_records': records, 'candidate_tool_roots': [{'path': str(root), 'exists': root.exists()} for root in candidates],
    'binaries': binary_metadata, 'mpirun': shutil.which('mpirun'),
    'device_work_launched': False, 'new_hccl_tests_run': False}))
