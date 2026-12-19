"""Green-only build verification of a pushed Combine candidate; no NPU launch."""
from pathlib import Path
import argparse
import json
import re
import shlex
import sys
import tempfile

import combine_deploy_ep16 as deploy

BUILD = r'''from pathlib import Path
import hashlib, json, os, re, shutil, signal, subprocess, sys
root = Path(destination)
sdk_candidates = [os.environ.get('ASCEND_HOME_PATH', ''), '/usr/local/Ascend/ascend-toolkit/latest', '/usr/local/Ascend/cann']
sdk = next((Path(path) for path in sdk_candidates if path and (Path(path) / 'bin/bisheng').is_file()), None)
tilexr = Path('/home/cyj/TileXR')
library_candidates = []
for variable in ['TILEXR_PREFIX', 'TILEXR_INSTALL', 'TILEXR_INSTALL_DIR']:
    value = os.environ.get(variable)
    if value:
        library_candidates.extend(Path(value) / name / 'libtile-comm.so' for name in ['lib64', 'lib'])
for directory in [os.environ.get('TILEXR_LIBRARY_DIR', ''), *os.environ.get('LD_LIBRARY_PATH', '').split(':')]:
    if directory:
        library_candidates.append(Path(directory) / 'libtile-comm.so')
library_candidates.extend(Path(directory) / 'libtile-comm.so' for directory in
                          ['/usr/local/lib64', '/usr/local/lib', '/usr/lib/aarch64-linux-gnu', '/usr/lib64'])
for pattern in ['*/lib64/libtile-comm.so', '*/lib/libtile-comm.so',
                '*/install/lib64/libtile-comm.so', '*/sdk-install/lib64/libtile-comm.so']:
    library_candidates.extend(Path('/home/cyj').glob(pattern))
library_candidates.extend(tilexr.rglob('libtile-comm.so'))
libraries = list(dict.fromkeys(path.resolve() for path in library_candidates if path.is_file()))
pairs = [(library, library.parent.parent / 'include') for library in libraries
         if (library.parent.parent / 'include/tilexr/comm/api.h').is_file()]
if not pairs:
    pairs = [(library, tilexr / 'include') for library in libraries
             if library.is_relative_to(tilexr.resolve()) and (tilexr / 'include/tilexr/comm/api.h').is_file()]
include = pairs[0][1] if pairs else next((path for path in [tilexr / 'install/include', tilexr / 'include']
                                        if (path / 'tilexr/comm/api.h').is_file()), None)
report = {'host': host, 'commit': revision, 'source': str(root), 'npu_launched': False,
          'cann_compiler_found': sdk is not None, 'tilexr_header_found': include is not None,
          'tilexr_library_count': len(libraries), 'matching_sdk_found': bool(pairs)}
if sdk is None or include is None:
    report.update(status='BLOCKED', reason='CANN_COMPILER_OR_TILEXR_HEADERS_NOT_FOUND')
    print('CZD_BUILD ' + json.dumps(report, sort_keys=True))
    sys.exit(1)
report.update(cann_root=str(sdk.resolve()), tilexr_include=str(include.resolve()))
versions = []
for path in [sdk / 'version.info', sdk / 'compiler/version.info', sdk / 'ascend_toolkit_install.info']:
    if path.is_file():
        for line in path.read_text(errors='replace').splitlines()[:64]:
            if re.match(r'(?i)^(?:version|package_version)\s*[:=]', line.strip()):
                versions.append(line.strip()[:100])
report['cann_version_metadata'] = versions
build = root / '.build/pooled_combine'
build.mkdir(parents=True, exist_ok=True)
environment = next((p for p in [sdk / 'set_env.sh', sdk.parent / 'set_env.sh'] if p.is_file()), None)
stages = []
def stage(name, argv, timeout):
    log = build / (name + '.log')
    lines = ['set -e']
    if environment:
        lines.append('source ' + shlex.quote(str(environment)))
    lines.append(shlex.join([str(x) for x in argv]))
    try:
        with log.open('wb') as capture:
            process = subprocess.Popen(['bash', '-lc', '\n'.join(lines)], stdin=subprocess.DEVNULL,
                                       stdout=capture, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                code = process.wait(timeout=timeout)
                item = {'stage': name, 'exit_code': code}
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
                item = {'stage': name, 'exit_code': None, 'status': 'TIMEOUT'}
    except OSError:
        item = {'stage': name, 'exit_code': 127, 'status': 'COMPILER_OR_LINKER_START_FAILED'}
    if item['exit_code'] != 0:
        text = log.read_bytes()[-65536:].decode('utf-8', errors='replace')
        item['errors'] = [line[:220] for line in text.splitlines() if re.search(r'error:|undefined reference|cannot find|No such file|not found', line, re.I)][:6]
    stages.append(item)
    return item['exit_code'] == 0
kernel_flags = ['-O2', '--npu-arch=dav-3510', '--cce-aicore-only', '-mllvm', '-enable-hiipu-vf-loop-unroll',
                '-mllvm', '-cce-aicore-dcpreload-args=false', '--cce-disable-vf-stack-reserved-ubuf',
                '-Wno-deprecated-declarations', '-std=c++20', '-I'+str(root/'deep_gemm/include'),
                '-I'+str(include), '-I'+str(sdk/'aarch64-linux/asc/include/adv_api')]
# Keep the same concepts workaround used by the repository build script.
os.environ['CCC_OVERRIDE_OPTIONS'] = '+-U__cpp_concepts'
device_ok = stage('device-compile', [sdk/'bin/bisheng', *kernel_flags, '-c', root/'tests/megamoe_pooled/combine_snapshot.asc', '-o', build/'combine.rel.o'], 240)
device_link_ok = device_ok and stage('device-link', [sdk/'bin/ld.lld', '-m', 'aicorelinux', '-Ttext', '0', '--no-mmap-output-file', build/'combine.rel.o', '-o', build/'combine.o'], 30)
cxx = os.environ.get('CXX', 'g++')
host_ok = stage('host-compile', [cxx, '-std=c++20', '-O2', '-Wall', '-Wextra', '-Werror', '-I'+str(root/'deep_gemm/include'),
                '-I'+str(include), '-I'+str(sdk/'include'), '-c', root/'tests/megamoe_pooled/combine_distributed_host.cpp',
                '-o', build/'combine_distributed_host.o'], 120)
host_link_ok = False
if pairs and host_ok:
    library = pairs[0][0].parent
    report['tilexr_library'] = str(library)
    host_link_ok = stage('host-link', [cxx, build/'combine_distributed_host.o', '-L'+str(library), '-ltile-comm',
                        '-L'+str(sdk/'lib64'), '-lascendcl', '-ldl', '-Wl,-rpath,'+str(library),
                        '-Wl,-rpath,'+str(sdk/'lib64'), '-o', build/'combine_distributed_host'], 30)
ok = device_link_ok and host_link_ok
report.update(status='PASS' if ok else ('BLOCKED' if device_link_ok and host_ok and not pairs else 'FAIL'),
              device_compiled=device_ok, device_linked=device_link_ok, host_compiled=host_ok, host_linked=host_link_ok,
              stages=stages)
if not pairs:
    report['missing_dependency'] = 'matching TileXR SDK headers/libtile-comm.so'
for name in ['combine.o', 'combine_distributed_host.o', 'combine_distributed_host']:
    path = build / name
    if path.is_file():
        report[name] = {'bytes': path.stat().st_size, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
print('CZD_BUILD ' + json.dumps(report, sort_keys=True))
sys.exit(0 if ok else 1)
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision = args['revision']
    if not re.fullmatch('[0-9a-f]{40}', revision):
        raise RuntimeError('invalid pinned candidate')
    host = '7.248.102.61'
    deploy.REVISION = revision
    deploy.DESTINATION = '/home/cyj/DeepGEMM-Ascend-combine-' + revision[:12]
    deploy.HOSTS = (host,)
    if deploy.main():
        return 1
    code = 'import shlex\nrevision=' + repr(revision) + '\nhost=' + repr(host) + '\ndestination=' + repr(deploy.DESTINATION) + '\n' + BUILD
    source = code.encode('utf-8')
    loader = 'import sys;exec(sys.stdin.buffer.read(int(sys.stdin.buffer.readline())))'
    with tempfile.TemporaryFile() as packet:
        packet.write(str(len(source)).encode('ascii') + b'\n' + source)
        packet.seek(0)
        log_start = deploy.LOG.stat().st_size
        try:
            output = deploy.remote(deploy.shutil.which('ssh'), host, 'python3 -c ' + shlex.quote(loader), 510, packet)
        except deploy.StepFailure as error:
            # Return only the controlled build report from the saved command
            # capture, rather than rerunning a possibly completed build.
            with deploy.LOG.open('rb') as capture:
                capture.seek(log_start)
                text = capture.read().decode('utf-8', errors='replace')
            reports = [line for line in text.splitlines() if line.startswith('CZD_BUILD ')]
            print(reports[-1] if reports else str(error), file=sys.stderr)
            return 1
    reports = [line for line in output.splitlines() if line.startswith('CZD_BUILD ')]
    if len(reports) != 1:
        raise RuntimeError('missing build report')
    print(reports[0])
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (deploy.StepFailure, RuntimeError) as error:
        print('BUILD_BLOCKED ' + str(error), file=sys.stderr)
        sys.exit(1)
