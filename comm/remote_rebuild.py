"""Prepare an isolated GCC14 prefix and retry the failed host extension build."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess


def main():
    root = Path(CONFIG['root'])
    container = CONFIG['container']
    old = json.loads((root / 'state.json').read_text())
    assert old['revision'] == CONFIG['revision'] and old['steps']['device_compile'] == 0
    assert old['steps']['host_compile'] == 1
    prefix = root / 'gcc14'
    logs = root / 'logs'
    report = dict(revision=CONFIG['revision'], status='FAIL', npu_test_run=False,
                  compiler_prefix=str(prefix), root=str(root), steps={})
    stage = 'compiler_environment'

    def command(label, argv, budget, env=None):
        report['active_stage'] = label
        (root / 'rebuild-state.json').write_text(json.dumps(report))
        log = logs / (label + '.log')
        with log.open('wb') as f:
            p = subprocess.run(argv, stdout=f, stderr=subprocess.STDOUT, timeout=budget + 20, env=env)
        report['steps'][label] = p.returncode
        if p.returncode:
            text = log.read_text(errors='replace').splitlines()
            report['failure_excerpt'] = [x[:400] for x in text if re.search(r'error:|fatal error|FAILED|Error|Traceback|RuntimeError|PackagesNotFound', x)][:8] or [x[:400] for x in text[-6:]]
            report['log'] = str(log)
            raise RuntimeError('HOST_REBUILD_STEP_FAILED')

    try:
        conda = Path('/home/miniconda3/bin/conda')
        assert conda.is_file()
        env = os.environ.copy()
        env['CONDA_PKGS_DIRS'] = str(root / 'conda-pkgs')
        env['CONDA_ENVS_PATH'] = str(root / 'conda-envs')
        # -k applies only to this approved internal-proxy download invocation.
        command(stage, ['timeout', '-k', '10', '720', str(conda), 'install', '-k', '--override-channels',
                        '-c', 'conda-forge', '--prefix', str(prefix), '-y', 'elfutils=0.196'], 720, env)
        assert (prefix / 'include/elfutils/libdwfl.h').is_file(), 'ELFUTILS_HEADER_MISSING'
        cxx = next((p for p in (prefix / 'bin/aarch64-conda-linux-gnu-c++',
                                prefix / 'bin/aarch64-conda-linux-gnu-g++') if p.is_file()), None)
        assert cxx is not None
        cc = prefix / 'bin/aarch64-conda-linux-gnu-cc'
        assert cc.is_file()
        report['cxx'] = str(cxx)
        stage = 'compiler_delivery'
        command(stage, ['docker', 'cp', str(prefix), container + ':' + str(root)], 120)
        setup = ('set -eo pipefail; '
                 'if test -f /usr/local/Ascend/cann-9.3.0/set_env.sh; then source /usr/local/Ascend/cann-9.3.0/set_env.sh; '
                 'else source /usr/local/Ascend/ascend-toolkit/set_env.sh; fi; '
                 'export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0 MAX_JOBS=4 DG_USE_LOCAL_VERSION=0; '
                 'export CXX=' + shlex.quote(str(cxx)) + ' CC=' + shlex.quote(str(cc)) + '; '
                 'export CPATH=' + shlex.quote(str(prefix / 'include')) + '; '
                 'export LIBRARY_PATH=' + shlex.quote(str(prefix / 'lib')) + '; '
                 'export LD_LIBRARY_PATH=' + shlex.quote(str(prefix / 'lib')) + ':"${LD_LIBRARY_PATH:-}"; '
                 'cd ' + shlex.quote(str(root / 'source')) + '; ')
        stage = 'format_check'
        code = '#include <format>\n#include <elfutils/libdwfl.h>\nint main(){auto x=std::format("{}",1);}\n'
        command(stage, ['docker', 'exec', container, 'timeout', '-k', '5', '30', 'bash', '-c',
                        setup + 'printf %s ' + shlex.quote(code) + ' | "$CXX" -std=c++20 -fsyntax-only -x c++ -'], 30)
        stage = 'host_rebuild'
        command(stage, ['docker', 'exec', container, 'timeout', '-k', '10', '480', 'bash', '-c',
                        setup + 'python3 setup.py build_ext --inplace'], 480)
        report['status'] = 'PASS'
        old['steps']['host_compile'] = 0
        old['status'] = 'PASS'
        old['compiler_prefix'] = str(prefix)
        old['cxx'] = str(cxx)
        old.pop('failure_excerpt', None)
        old.pop('failure_stage', None)
        old.pop('error_type', None)
        (root / 'state.json').write_text(json.dumps(old, indent=2))
    except Exception as exc:
        report.update(failure_stage=stage, error_type=type(exc).__name__)
    (root / 'rebuild-state.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if report['status'] == 'PASS' else 2


raise SystemExit(main())
