"""Build an isolated copy of installed HCCL Test and inspect launch prerequisites without NPU work."""
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import socket
import subprocess

toolkit = pathlib.Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
installed = toolkit / 'tools/hccl_test'
root = pathlib.Path.home() / 'work/tilexr_moonep_validation/hccl-qualification/cann-9.2.2'
root.mkdir(parents=True, exist_ok=True)
source = root / 'source'
source_files = sorted(path for path in installed.rglob('*') if path.is_file())
manifest = {path.relative_to(installed).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in source_files}
identity = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
identity_file = root / 'source-identity.json'
if source.exists():
    assert json.loads(identity_file.read_text())['source_sha256'] == identity
else:
    shutil.copytree(installed, source)
    identity_file.write_text(json.dumps({'source_sha256': identity, 'files': manifest}, indent=2))
binary = source / 'bin/all_reduce_test'
log = root / 'build.log'
script = 'set -e\nsource ' + shlex.quote(str(toolkit / 'set_env.sh')) + '\n'
script += shlex.join(['make', '-C', str(source), '-j8', 'MPI_HOME=/usr/local/openmpi', 'ASCEND_DIR=' + str(toolkit)]) + '\n'
with log.open('wb') as stream:
    built = subprocess.run(['bash', '-c', script], stdout=stream, stderr=subprocess.STDOUT, timeout=240)
result = {'status': 'PASS' if built.returncode == 0 and binary.is_file() else 'FAIL',
    'hostname': socket.gethostname(), 'source_sha256': identity, 'build_exit_code': built.returncode,
    'private_source': str(source), 'build_log': str(log), 'device_work_launched': False}
if result['status'] != 'PASS':
    result['error_tail'] = [line[:500] for line in log.read_text(errors='replace').splitlines()[-12:]]
else:
    result['binary'] = {'path': str(binary), 'sha256': hashlib.sha256(binary.read_bytes()).hexdigest(),
                        'bytes': binary.stat().st_size}
    readme = (source / 'README_en.md').read_text(errors='replace')
    options = []
    for line in readme.splitlines():
        cells = [cell.strip() for cell in line.split('|')]
        if len(cells) >= 4 and any(re.fullmatch(r'`?-[A-Za-z]`?', cell) for cell in cells):
            options.append({'parameter': cells[1][:80], 'description': cells[2][:220]})
    result['documented_options'] = options[:32]
    result['aiv_only_documented'] = 'aiv_only' in readme
    result['ccl_kernel_metadata'] = [str(path) for path in (toolkit / 'opp').rglob('ccl_kernel.json')][:12]
    mpi_calls = []
    for path in sorted(source.rglob('*.cc')) + sorted(source.rglob('*.cpp')):
        if path.stat().st_size > 262144:
            continue
        for number, line in enumerate(path.read_text(errors='replace').splitlines(), 1):
            for call in re.findall(r'\b(MPI_Init_thread|MPI_Init|MPI_Comm_rank|MPI_Comm_size|PrintUsage|PrintHelp|aclrtSetDevice|aclInit)\s*\(', line):
                if len(mpi_calls) < 30:
                    mpi_calls.append({'file': path.relative_to(source).as_posix(), 'line': number, 'call': call})
    result['initialization_call_metadata'] = mpi_calls
    host_check = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
        '-o', 'StrictHostKeyChecking=accept-new', '-o', 'UserKnownHostsFile=' + str(root / 'known_hosts'),
        'ma-user@4.30.87.23', 'hostname'], capture_output=True, text=True, timeout=10)
    result['ma2_to_ma0_existing_ssh'] = {'exit_code': host_check.returncode,
        'hostname': host_check.stdout.strip() if host_check.returncode == 0 else None,
        'error_category': 'authentication' if 'Permission denied' in host_check.stderr else
                          'connection' if host_check.returncode else None}
(root / 'build-result.json').write_text(json.dumps(result, indent=2))
print(json.dumps(result))
raise SystemExit(0 if result['status'] == 'PASS' else 1)
