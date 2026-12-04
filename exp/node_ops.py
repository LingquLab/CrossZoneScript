"""绿区节点的限定部署、空闲检查与结果读取操作。"""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile

ROOT = Path('/home/c00996840/ai/exp')
STANDARD = PAYLOAD.get('device_cxx_standard', 'c++20')
assert STANDARD in ('c++20', 'c++17')
BASE = ROOT / ('.exp-validation/clock-focused-cxx17' if STANDARD == 'c++17' else '.exp-validation/clock-focused')
PYTHON = '/home/anaconda3/envs/arc-vexa/bin/python'
CANN = Path('/home/Ascend/cann-9.2.0')
TOOL = Path('/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13')


def main():
    action = PAYLOAD['action']
    report = dict(status='failed', action=action, npu_tests_run=False)
    try:
        if action in ('prepare', 'install', 'verify-existing'):
            assert not ROOT.is_symlink() and not (ROOT / '.exp-validation').is_symlink()
            revision = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], timeout=15).decode().strip()
            assert revision == PAYLOAD['manifest']['commit']
            assert not subprocess.check_output(['git', '-C', str(ROOT), 'status', '--porcelain'], timeout=15).strip()
            for relative, digest in PAYLOAD['manifest']['source_files_sha256'].items():
                assert hashlib.sha256((ROOT / relative).read_bytes()).hexdigest() == digest, 'source_hash_mismatch'
            if action in ('prepare', 'verify-existing'):
                processes = subprocess.check_output(['ps', '-eo', 'pid=,args='], timeout=15).decode()
                active = [line for line in processes.splitlines() if str(ROOT / '.exp-validation/clock-focused') in line
                          and any(word in line for word in ('torch.distributed.run', 'clock_bench.py', 'node_runner.py'))]
                assert not active, 'active_existing_benchmark_requires_inspection'
            if action == 'prepare':
                if PAYLOAD['controller']:
                    assert (BASE / 'manifest.json').is_file()
                else:
                    assert not BASE.exists(), 'existing_deployment_inspect_first'
                (ROOT / '.exp-validation').mkdir(exist_ok=True)
                report.update(status='passed', source_verified=True)
            else:
                if action == 'install':
                    archive = Path(PAYLOAD['archive'])
                    assert archive.parent == ROOT / '.exp-validation' and archive.name.startswith('clock-focused-transfer-')
                    assert hashlib.sha256(archive.read_bytes()).hexdigest() == PAYLOAD['archive_sha256']
                    if not PAYLOAD['controller']:
                        BASE.mkdir()
                        with tarfile.open(archive) as package:
                            for member in package:
                                relative = PurePosixPath(member.name)
                                assert member.isfile() and not relative.is_absolute() and '..' not in relative.parts
                                target = BASE.joinpath(*relative.parts)
                                target.parent.mkdir(parents=True, exist_ok=True)
                                assert not target.exists()
                                with package.extractfile(member) as source, target.open('xb') as output:
                                    while True:
                                        chunk = source.read(1048576)
                                        if not chunk:
                                            break
                                        output.write(chunk)
                manifest = json.loads((BASE / 'manifest.json').read_text())
                assert manifest['binary_sha256'] == PAYLOAD['manifest']['binary_sha256']
                binary = Path(manifest['binary'])
                assert binary.parent == BASE / 'site/exp_clock_pr1'
                assert hashlib.sha256(binary.read_bytes()).hexdigest() == manifest['binary_sha256']
                for relative, digest in PAYLOAD['bundle_files_sha256'].items():
                    assert hashlib.sha256((BASE / relative).read_bytes()).hexdigest() == digest, 'bundle_file_hash_mismatch'
                for name in ('clock_align.py', 'timer.py'):
                    assert hashlib.sha256((BASE / 'site/exp_clock_pr1/mega' / name).read_bytes()).hexdigest() == manifest['source_files_sha256']['deep_gemm/mega/' + name]
                lib = CANN / 'lib64/libhcomm.so'
                assert hashlib.sha256(lib.read_bytes()).hexdigest() == 'a84d76e3d408cfcdbff2662823cd3b049b7ea638eb8ed421f22f052efb46d6c8'
                libs = ':'.join(map(str, [TOOL / 'lib', Path('/home/anaconda3/envs/arc-vexa/lib'), CANN / 'lib64']))
                libs += ':/usr/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common'
                probe = ('import pathlib,json,exp_clock_pr1; from exp_clock_pr1 import _C; '
                         'from exp_clock_pr1.mega.clock_align import ClockAlign; '
                         'assert callable(ClockAlign) and _C._clock_align_mailbox_bytes==128; '
                         'print(json.dumps(dict(import_passed=True,mailbox_bytes=_C._clock_align_mailbox_bytes)))')
                p = subprocess.run(['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"',
                    'exp-clock-import', str(CANN / 'set_env.sh'), 'env', 'ASCEND_HOME_PATH=' + str(CANN),
                    'ASCEND_TOOLKIT_HOME=' + str(CANN), 'LD_LIBRARY_PATH=' + libs,
                    'PYTHONPATH=' + str(BASE / 'site'), PYTHON, '-B', '-c', probe],
                    cwd=BASE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90)
                with (BASE / 'deployment-import.log').open('wb') as log:
                    log.write(p.stdout)
                    log.write(p.stderr)
                assert p.returncode == 0, 'focused_import_failed_read_node_log'
                report.update(status='passed', import_passed=True, binary_sha256=manifest['binary_sha256'],
                              source_verified=True, target=str(BASE))
                (ROOT / 'run/scripts').mkdir(parents=True, exist_ok=True)
                (ROOT / 'run/scripts/clock-focused-deployment.json').write_text(json.dumps(report, indent=2))
        elif action == 'occupancy':
            inventory = dict(version=1, defaults=dict(devices=list(range(8)), probe_timeout_seconds=12),
                             environments=[dict(name='exp-local', ssh='local')])
            wait = PAYLOAD.get('wait', 0)
            assert wait in (0, 120)
            p = subprocess.run(['python3', '-B', str(BASE / 'check_npu_status.py'), '-',
                                '--wait-timeout', str(wait), '--interval', '5'],
                               input=json.dumps(inventory).encode(), stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, timeout=wait + 60)
            data = json.loads(p.stdout)
            devices = [dict(id=d['id'], state=d['state']) for e in data['environments'] for d in e['devices']]
            report.update(status='passed', inspection_complete=True, devices=devices,
                          safe_to_use=p.returncode == 0 and data.get('safe_to_use') is True and len(devices) == 8)
        elif action == 'collect':
            run_id, index = PAYLOAD['run_id'], PAYLOAD['node_rank']
            assert run_id.replace('-', '').replace('_', '').isalnum() and 0 <= index < 8
            output = ROOT / 'run' / run_id
            ranks = []
            for path in sorted(output.glob('rank-*.json')):
                row = json.loads(path.read_text())
                assert index * 8 <= row['rank'] < index * 8 + 8 and row['run_id'] == run_id
                for sample in row['samples']:
                    sample.pop('raw_clock_samples', None)
                ranks.append(row)
            report.update(status='passed', output=str(output), ranks=ranks)
            log = output / 'torchrun.log'
            if log.is_file():
                errors = [line[:260] for line in log.read_text(errors='replace').splitlines()
                          if re.search(r'Error|Exception|error:|not found|undefined|failed', line)
                          and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)]
                report['error_excerpt'] = list(dict.fromkeys(errors[:2] + errors[-2:]))
        else:
            raise AssertionError('unsupported_action')
    except Exception as exc:
        report.update(status='failed', error_type=type(exc).__name__,
                      reason=str(exc)[:160] if isinstance(exc, AssertionError) else 'read_node_operation_log')
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
