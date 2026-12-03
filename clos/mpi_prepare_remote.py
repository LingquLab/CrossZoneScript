"""先寻找已有 MPI；确实缺少时仅在实验目录安装 mpich，再读取官方 HCCL 帮助。"""

import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import traceback


def main(args):
    session = Path('/home/c00996840/ai/TileXR/validation/c9791fa9-c47b-4bfc-85f4-4493217b2fbe')
    root = session / args['run_id']
    root.mkdir(exist_ok=False)
    env = dict(os.environ)
    env.update(json.loads((session / args['build_run_id'] / 'run-env.json').read_text()))
    result = {'status': 'FAIL', 'root': str(root), 'npu_workloads_started': False}
    try:
        search = subprocess.run(['find', '/usr/local', '/opt', '/root', '/home/c00996840/ai',
                                 '-maxdepth', '7', '(', '-name', 'libmpi.so.12', '-o',
                                 '-name', 'mpirun', '-o', '-name', 'mpiexec', ')'],
                                capture_output=True, timeout=45)
        paths = [Path(line) for line in search.stdout.decode(errors='replace').splitlines()]
        libraries = [path for path in paths if path.name == 'libmpi.so.12' and path.is_file()]
        launchers = [path for path in paths if path.name in ['mpirun', 'mpiexec'] and path.is_file()]
        result['existing_mpi_paths'] = [str(path) for path in libraries + launchers][:25]
        if not libraries or not launchers:
            target = root / 'mpi'
            with (root / 'pip-install.log').open('wb') as log:
                install = subprocess.run([sys.executable, '-m', 'pip', 'install', '--target', str(target),
                    '--no-deps', '--only-binary=:all:', '--index-url', 'https://pypi.org/simple',
                    '--trusted-host', 'pypi.org', '--trusted-host', 'files.pythonhosted.org',
                    '--disable-pip-version-check', 'mpich'], stdout=log, stderr=subprocess.STDOUT,
                    timeout=180, env=env)
            if install.returncode:
                result['install_diagnostic'] = (root / 'pip-install.log').read_text(errors='replace').splitlines()[-6:]
                raise RuntimeError('isolated_mpich_install_failed')
            libraries = [path for path in target.rglob('libmpi.so.12') if path.is_file()]
            launchers = [path for name in ['mpirun', 'mpiexec'] for path in target.rglob(name) if path.is_file()]
            result['isolated_install'] = str(target)
            result['download_tls_option'] = 'pip --trusted-host pypi.org --trusted-host files.pythonhosted.org; command-local only'
        assert libraries and launchers, 'mpi_components_unavailable'
        launcher = launchers[0]
        launcher.chmod(launcher.stat().st_mode | 0o111) if str(launcher).startswith(str(root)) else None
        libdirs = list(dict.fromkeys(str(path.parent) for path in libraries))
        env['LD_LIBRARY_PATH'] = ':'.join(libdirs + [env['LD_LIBRARY_PATH']])
        env['PATH'] = str(launcher.parent) + ':' + env['PATH']
        binary = Path('/usr/local/Ascend/cann-9.2.T101/tools/hccl_test/bin/all_reduce_test')
        ldd = subprocess.run(['ldd', str(binary)], capture_output=True, env=env, timeout=15)
        (root / 'ldd.log').write_bytes(ldd.stdout + ldd.stderr)
        assert ldd.returncode == 0 and b'not found' not in ldd.stdout, 'hccl_dependencies_not_resolved'
        help_result = subprocess.run([str(binary), '-h'], capture_output=True, env=env, timeout=15)
        help_text = (help_result.stdout + help_result.stderr).decode(errors='replace')
        (root / 'hccl-help.log').write_text(help_text)
        result.update(launcher=str(launcher), mpi_libraries=[str(path) for path in libraries],
                      hccl_test=str(binary), help_exit=help_result.returncode, help=help_text[:14000])
        version = subprocess.run([str(launcher), '--version'], capture_output=True, env=env, timeout=10)
        result['mpi_version'] = (version.stdout + version.stderr).decode(errors='replace').splitlines()[:5]
        (root / 'mpi-env.json').write_text(json.dumps({key: env[key] for key in ['PATH', 'LD_LIBRARY_PATH']}))
        result['status'] = 'PASS'
    except Exception as error:
        result.update(reason=str(error)[:1200], error_type=type(error).__name__)
        (root / 'failure.txt').write_text(traceback.format_exc())
    (root / 'result.json').write_text(json.dumps(result, indent=2))
    print('CZ_CLOS_RESULT ' + json.dumps(result), flush=True)
    return 0 if result['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main(json.loads(base64.urlsafe_b64decode(sys.argv[1]))))
