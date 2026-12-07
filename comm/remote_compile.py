"""Host-side isolated delivery and bounded container compilation; no NPU calls."""
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import tarfile


def main():
    root = Path(CONFIG['root'])
    container = CONFIG['container']
    logs = root / 'logs'
    logs.mkdir(exist_ok=True)
    report = dict(revision=CONFIG['revision'], status='FAIL', npu_test_run=False,
                  container=container, root=str(root), steps={})
    stage = 'archive_hash'

    def command(label, argv, budget):
        report['active_stage'] = label
        (root / 'state.json').write_text(json.dumps(report))
        log = logs / (label + '.log')
        with log.open('wb') as f:
            p = subprocess.run(argv, stdout=f, stderr=subprocess.STDOUT, timeout=budget + 20)
        report['steps'][label] = p.returncode
        if p.returncode:
            text = log.read_text(errors='replace').splitlines()
            report['failure_excerpt'] = [x[:400] for x in text if re.search(r'error:|fatal error|FAILED|Error|Traceback|RuntimeError', x)][:8] or text[-6:]
            report['log'] = str(log)
            raise RuntimeError('COMPILE_STEP_FAILED')

    try:
        archive = root / 'source.tar'
        assert hashlib.sha256(archive.read_bytes()).hexdigest() == CONFIG['sha256']
        stage = 'archive_members'
        with tarfile.open(archive) as tar:
            for member in tar:
                assert not member.name.startswith('/') and '..' not in Path(member.name).parts
                assert member.isfile() or member.isdir()
        stage = 'container_directory'
        command(stage, ['docker', 'exec', container, 'mkdir', '-p', str(root / 'source')], 20)
        command('container_delivery', ['docker', 'cp', str(archive), container + ':' + str(archive)], 60)
        command('container_extract', ['docker', 'exec', container, 'tar', '-xf', str(archive), '-C', str(root / 'source')], 30)
        prefix = ('set -eo pipefail; '
                  'if test -f /usr/local/Ascend/cann-9.3.0/set_env.sh; then source /usr/local/Ascend/cann-9.3.0/set_env.sh; '
                  'else source /usr/local/Ascend/ascend-toolkit/set_env.sh; fi; '
                  'export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0; '
                  'export MAX_JOBS=4 DG_USE_LOCAL_VERSION=0; '
                  'cd ' + shlex.quote(str(root / 'source')) + '; ')
        if CONFIG.get('toolchain'):
            toolchain = Path(CONFIG['toolchain'])
            assert (toolchain / 'bin/aarch64-conda-linux-gnu-c++').is_file()
            prefix += ('export CXX=' + shlex.quote(str(toolchain / 'bin/aarch64-conda-linux-gnu-c++')) +
                       ' CC=' + shlex.quote(str(toolchain / 'bin/aarch64-conda-linux-gnu-cc')) + '; '
                       'export CPATH=' + shlex.quote(str(toolchain / 'include')) + '; '
                       'export LIBRARY_PATH=' + shlex.quote(str(toolchain / 'lib')) + '; '
                       'export LD_LIBRARY_PATH=' + shlex.quote(str(toolchain / 'lib')) + ':"${LD_LIBRARY_PATH:-}"; ')
            report['compiler_prefix'] = str(toolchain)
        for stage, cmd, budget in [
            ('cpu_tests', "python3 -m unittest discover -s tests/comm_scenarios -p 'test_*.py' -v", 45),
            ('device_compile', 'python3 tests/comm_scenarios/compile.py --sdk /usr/local/Ascend/cann-9.3.0 --output ' + shlex.quote(str(root / 'device')), 480),
            ('host_compile', 'python3 setup.py build_ext --inplace', 480),
        ]:
            command(stage, ['docker', 'exec', container, 'timeout', '-k', '10', str(budget), 'bash', '-c', prefix + cmd], budget)
        report['status'] = 'PASS'
    except Exception as exc:
        report.update(failure_stage=stage, error_type=type(exc).__name__)
    (root / 'state.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report['status'] == 'PASS' else 2


raise SystemExit(main())
