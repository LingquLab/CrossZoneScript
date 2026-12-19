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
import hashlib, json, os, re, shutil, subprocess, sys
root = Path(destination)
sdk_candidates = [os.environ.get('ASCEND_HOME_PATH', ''), '/usr/local/Ascend/ascend-toolkit/latest', '/usr/local/Ascend/cann']
sdk = next((Path(path) for path in sdk_candidates if path and (Path(path) / 'bin/bisheng').is_file()), None)
tilexr = Path('/home/cyj/TileXR')
libraries = sorted({path.resolve() for path in tilexr.rglob('libtile-comm.so') if path.is_file()}, key=str)
pairs = []
for library in libraries:
    for include in [library.parent.parent / 'include', tilexr / 'install/include', tilexr / 'include']:
        if (include / 'tilexr/comm/api.h').is_file():
            pairs.append((include.resolve(), library.parent))
            break
report = {'host': host, 'commit': revision, 'source': str(root), 'npu_launched': False}
if sdk is None or not pairs:
    report.update(status='BLOCKED', reason='CANN_COMPILER_OR_TILEXR_SDK_NOT_FOUND',
                  cann_compiler_found=sdk is not None, tilexr_library_count=len(libraries), tilexr_sdk_found=bool(pairs))
    print('CZD_BUILD ' + json.dumps(report, sort_keys=True))
    sys.exit(1)
include, library = pairs[0]
environment_files = [sdk / 'set_env.sh', sdk.parent / 'set_env.sh']
environment = next((path for path in environment_files if path.is_file()), None)
report.update(cann_root=str(sdk.resolve()), tilexr_include=str(include), tilexr_library=str(library))
versions = []
for path in [sdk / 'version.info', sdk / 'compiler/version.info', sdk / 'ascend_toolkit_install.info']:
    if path.is_file():
        for line in path.read_text(errors='replace').splitlines()[:64]:
            if re.match(r'(?i)^(?:version|package_version)\s*[:=]', line.strip()):
                versions.append(line.strip()[:100])
report['cann_version_metadata'] = versions
log = root / 'build-only.log'
build = root / '.build/pooled_combine'
parts = ['set -e']
if environment is not None:
    parts.append('source ' + shlex.quote(str(environment)))
parts.extend(['export ASCEND_HOME_PATH=' + shlex.quote(str(sdk)),
              'export TILEXR_INCLUDE_DIR=' + shlex.quote(str(include)),
              'export TILEXR_LIBRARY_DIR=' + shlex.quote(str(library)),
              'bash ' + shlex.quote(str(root / 'tests/megamoe_pooled/run_combine_distributed.sh')) + ' build ' + shlex.quote(str(build))])
try:
    with log.open('wb') as capture:
        result = subprocess.run(['bash', '-lc', '\n'.join(parts)], stdout=capture, stderr=subprocess.STDOUT, timeout=300)
    ok = result.returncode == 0 and (build / 'combine.o').is_file() and (build / 'combine_distributed_host').is_file()
    report.update(status='PASS' if ok else 'FAIL', exit_code=result.returncode)
except subprocess.TimeoutExpired:
    ok = False
    report.update(status='TIMEOUT', reason='BUILD_PROCESS_TIMEOUT')
for name in ['combine.o', 'combine_distributed_host']:
    path = build / name
    if path.is_file():
        report[name] = {'bytes': path.stat().st_size, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
if not ok:
    text = log.read_bytes()[-65536:].decode('utf-8', errors='replace')
    report['errors'] = [line[:220] for line in text.splitlines() if re.search(r'error:|undefined reference|cannot find|No such file|not found', line, re.I)][:8]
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
            output = deploy.remote(deploy.shutil.which('ssh'), host, 'python3 -c ' + shlex.quote(loader), 330, packet)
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
