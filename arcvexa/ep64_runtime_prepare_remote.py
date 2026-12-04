"""安装已校验 wheel 并检查导入及占用；不创建 EPBuffer、不运行设备测试。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path('/home/c00996840/ai/ArcVexa')
PYTHON = Path('/home/anaconda3/envs/arc-vexa/bin/python')
CANN = Path('/home/Ascend/cann-9.2.0')
TOOL = ROOT / '.arcvexa/toolchains/gcc13'
TARGET = PYTHON.parent.parent / 'lib/arcvexa/backends/deepep-ascend'


def main():
    receipt = ROOT / 'run/scripts/ep64-runtime-prepare-result.json'
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    previous_occupancy = None
    if receipt.exists():
        assert globals().get('RESUME_OCCUPANCY', False), 'prior_runtime_prepare_requires_read_only_inspection'
        prior = json.loads(receipt.read_text())
        assert prior['status'] == 'failed' and prior['failed_stage'] == 'occupancy'
        assert not prior.get('wheel_installed') and not prior.get('import_passed')
        # 上次停在安装之前；只读取占用 JSON，不重放已完成的安装。
        for line in Path(prior['log']).read_text(errors='replace').splitlines():
            if line.startswith('{'):
                try:
                    candidate = json.loads(line)
                    if 'safe_to_use' in candidate:
                        previous_occupancy = {k: candidate[k] for k in ('status', 'safe_to_use', 'environments')}
                except ValueError:
                    pass
        receipt.rename(receipt.with_name('ep64-runtime-prepare-previous-' + stamp + '.json'))
    log_path = ROOT / 'run/scripts' / ('ep64-runtime-prepare_' + stamp + '.log')
    result = dict(status='failed', tests_run=False, npu_tests_run=False, log=str(log_path))
    if previous_occupancy:
        result['previous_devices'] = [dict(id=d['id'], state=d['state'])
            for e in previous_occupancy['environments'] for d in e['devices']]
    stage = 'verify_build_receipt'
    with log_path.open('xb') as log:
        def run(argv, timeout=90, env=None, data=None, accepted=(0,)):
            p = subprocess.run(list(map(str, argv)), input=data, env=env, cwd=ROOT,
                               stdout=subprocess.PIPE, stderr=log, timeout=timeout)
            log.write(p.stdout)
            log.flush()
            assert p.returncode in accepted, 'command_exit_' + str(p.returncode)
            return p.stdout.decode().strip()
        try:
            build = json.loads((ROOT / 'run/scripts/ep64-deepep-build-result.json').read_text())
            assert build['status'] == 'passed' and build['native_build_passed']
            assert build['backend_revision'] == 'f5ea3045ba7f5c181b10f804f1eabd572db7b431'
            assert (ROOT / 'REVISION').read_text().strip() == '323e1f5942b7cfb3eb856fc8c3a21f3881f2c151'
            wheel = Path(build['wheel'])
            assert wheel.parent == ROOT / '.arcvexa/packages/ep64-deepep'
            with wheel.open('rb') as f:
                assert hashlib.file_digest(f, 'sha256').hexdigest() == build['wheel_sha256']
            with (CANN / 'lib64/libhcomm.so').open('rb') as f:
                assert hashlib.file_digest(f, 'sha256').hexdigest() == 'a84d76e3d408cfcdbff2662823cd3b049b7ea638eb8ed421f22f052efb46d6c8'
            stage = 'occupancy'
            inventory = dict(version=1, defaults=dict(devices=list(range(8)), probe_timeout_seconds=12),
                             environments=[dict(name='ep64-local', ssh='local')])
            wait = globals().get('WAIT_OCCUPANCY', 0)
            occupancy = json.loads(run([sys.executable, '-B', '-c', STATUS_SOURCE, '-',
                                       '--wait-timeout', str(wait), '--interval', '5'],
                                       timeout=wait + 60, data=json.dumps(inventory).encode(), accepted=(0, 1, 3)))
            devices = [dict(id=d['id'], state=d['state']) for e in occupancy['environments'] for d in e['devices']]
            result.update(devices=devices, safe_to_use=occupancy['safe_to_use'])
            assert occupancy['safe_to_use'] is True and len(devices) == 8, 'npu_busy_or_indeterminate_no_install_or_test'
            stage = 'install_backend'
            env = dict(os.environ)
            env.pop('PYTHONPATH', None)
            run([PYTHON, '-I', '-m', 'pip', 'install', '--no-index', '--no-deps', '--upgrade',
                 '--target', TARGET, wheel], env=env)
            result['wheel_installed'] = True
            stage = 'import_backend'
            env.update(PYTHONPATH=str(TARGET))
            probe = '''import json,pathlib,torch,torch_npu,deep_ep
from deep_ep import EPBuffer
assert callable(EPBuffer.dispatch) and callable(EPBuffer.combine)
assert pathlib.Path(deep_ep.__file__).is_relative_to(pathlib.Path(TARGET))
loaded=sorted({line.split()[-1] for line in pathlib.Path('/proc/self/maps').read_text().splitlines() if 'libhcomm.so' in line})
assert loaded and all(pathlib.Path(p).resolve()==pathlib.Path(CANN+'/lib64/libhcomm.so').resolve() for p in loaded)
print(json.dumps(dict(torch=str(torch.__version__),torch_npu=str(torch_npu.__version__),module=deep_ep.__file__,hcomm_loaded=loaded)))
'''
            probe = 'TARGET=' + repr(str(TARGET)) + '\nCANN=' + repr(str(CANN)) + '\n' + probe
            shell = ('source "$1" >/dev/null || exit $?; cann_home=$2; tool_lib=$3; python_lib=$4; shift 4; '
                     'export ASCEND_HOME_PATH="$cann_home" ASCEND_TOOLKIT_HOME="$cann_home"; '
                     'export LD_LIBRARY_PATH="$tool_lib:$python_lib:$cann_home/lib64:/usr/lib64:'
                     '/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${LD_LIBRARY_PATH:-}"; '
                     'exec "$@"')
            imported = json.loads(run(['bash', '-c', shell, 'arcvexa-runtime', CANN / 'set_env.sh', CANN,
                                      TOOL / 'lib', PYTHON.parent.parent / 'lib', PYTHON, '-B', '-c', probe],
                                     env=env, timeout=120))
            result.update(import_passed=True, imported=imported, target=str(TARGET), cann_root=str(CANN))
            if HOST == HOSTS[0]:
                stage = 'controller_peer_authentication'
                peers = []
                for host in HOSTS[1:]:
                    p = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
                                        '-o', 'StrictHostKeyChecking=accept-new', 'root@' + host, 'true'],
                                       stdout=log, stderr=log, timeout=10)
                    peers.append(dict(host=host, exit_code=p.returncode))
                result['controller_peer_authentication'] = peers
                # An unavailable server-side identity does not invalidate the installed runtime.
                result['server_controller_available'] = all(p['exit_code'] == 0 for p in peers)
            result['status'] = 'passed'
        except Exception as error:
            result.update(failed_stage=stage, error_type=type(error).__name__, reason=str(error)[:200])
    if result['status'] != 'passed':
        lines = log_path.read_text(errors='replace').splitlines()
        result['error_excerpt'] = [line[:350] for line in lines if re.search(
            r'Error|error:|not found|undefined symbol|GLIBC|AssertionError', line)
            and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)][-6:]
    receipt.write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
