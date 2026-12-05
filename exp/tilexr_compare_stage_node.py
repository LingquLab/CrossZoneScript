"""八机对比节点：校验固定产物、等待统一放行，只收尾本轮可核验的进程。"""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import signal
import subprocess
import sys
import tarfile
import time

ROOT = Path('/home/c00996840/ai/exp')
VALIDATION = ROOT / '.exp-validation'
CANN = Path('/home/c00996840/pkg/cann-9.3.0')
PYTHON = '/home/anaconda3/envs/arc-vexa/bin/python'
TOOLCHAIN = '/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13'
BACKEND_SHA256 = '7d06b6240eca432f52ac3a4a6c345e7ab762d4d7de7a36b0710b70f53097d748'
HCOMM_SHA256 = '4d0e1ab682caf161d62d86ca59bcb59161c50397b21b29fe5868a841694bea50'
LIBRARIES = ('libascendcl.so', 'libhccl.so', 'libhcomm.so', 'libopapi.so', 'libruntime.so')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def paths(payload):
    commit = payload['commit']
    assert re.fullmatch(r'[0-9a-f]{40}', commit)
    run_id = payload.get('run_id')
    if run_id is not None:
        assert re.fullmatch(r'tilexr-ep(?:8|16|64)-[a-f0-9]{12}-(?:fresh|reuse)-[0-9_]+', run_id)
    base = VALIDATION / ('tilexr-' + commit[:12])
    control = ROOT / 'run/scripts' / run_id / 'node-control' if run_id else None
    output = ROOT / 'run' / run_id if run_id else None
    return base, control, output


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def checkpoint(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2), encoding='utf-8')
    temporary.replace(path)


def occupancy(payload):
    base, _, _ = paths(payload)
    tool = base / 'stage_support/check_npu_status.py'
    source = globals().get('STATUS_SOURCE')
    command = ['python3', '-B', '-c', source, '-'] if source is not None else ['python3', '-B', str(tool), '-']
    inventory = dict(version=1, defaults=dict(devices=list(range(8)), probe_timeout_seconds=12),
                     environments=[dict(name='tilexr-stage-local', ssh='local')])
    process = subprocess.run(command, input=json.dumps(inventory).encode(),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=55)
    data = json.loads(process.stdout)
    devices = [dict(id=row['id'], state=row['state']) for env in data['environments'] for row in env['devices']]
    return dict(status='passed' if process.returncode == 0 and data.get('safe_to_use') is True else 'failed',
                safe_to_use=process.returncode == 0 and data.get('safe_to_use') is True,
                devices=devices)


def environment(payload):
    backend = ROOT / '.exp-validation/dispatch-backend-weekly93'
    native = list((backend / 'site/deep_ep').glob('_C.*.so'))
    assert len(native) == 1 and digest(native[0]) == BACKEND_SHA256, 'backend_binary_mismatch'
    for relative, expected in payload['backend_files'].items():
        file = backend / 'site' / relative
        assert file.is_file() and not file.is_symlink() and digest(file) == expected, 'backend_python_file_mismatch'
    libraries = {name: digest(CANN / 'lib64' / name) for name in LIBRARIES}
    assert libraries['libhcomm.so'] == HCOMM_SHA256, 'weekly93_hcomm_mismatch'
    assert Path(PYTHON).is_file() and (Path(TOOLCHAIN) / 'bin/aarch64-conda-linux-gnu-c++').is_file()
    return dict(status='passed', backend_binary_sha256=BACKEND_SHA256,
                library_fingerprints=libraries, cann_root=str(CANN))


def verify_deployment(payload):
    base, _, _ = paths(payload)
    for relative, expected in payload['digests'].items():
        part = PurePosixPath(relative)
        assert not part.is_absolute() and '..' not in part.parts
        file = base.joinpath(*part.parts)
        assert file.is_file() and not file.is_symlink() and digest(file) == expected, 'deployed_file_hash_mismatch'
    assert digest(next((base / 'clock/site/exp_clock_pr1').glob('_C.*.so'))) == payload['clock_binary_sha256']
    return dict(status='passed', files_verified=len(payload['digests']))


def install(payload):
    base, _, _ = paths(payload)
    archive = Path(payload['archive'])
    assert archive.parent == VALIDATION and archive.name.startswith('tilexr-transfer-')
    assert archive.is_file() and digest(archive) == payload['archive_sha256']
    assert not VALIDATION.is_symlink() and not base.is_symlink()
    base.mkdir(exist_ok=True)
    with tarfile.open(archive) as package:
        names = set()
        for member in package:
            part = PurePosixPath(member.name)
            assert member.isfile() and not part.is_absolute() and '..' not in part.parts
            assert member.name in payload['digests'] and member.name not in names, 'unexpected_tar_member'
            names.add(member.name)
            target = base.joinpath(*part.parts)
            current = base
            for component in part.parts[:-1]:
                current = current / component
                assert not current.is_symlink(), 'symlink_deployment_parent'
                current.mkdir(exist_ok=True)
            assert not target.is_symlink(), 'symlink_deployment_file'
            expected = payload['digests'][member.name]
            if target.exists():
                assert target.is_file() and digest(target) == expected, 'existing_artifact_differs'
                continue
            with package.extractfile(member) as stream:
                content = stream.read()
            assert hashlib.sha256(content).hexdigest() == expected, 'archive_member_hash_mismatch'
            with target.open('xb') as stream:
                stream.write(content)
    assert names == set(payload['digests']), 'missing_archive_member'
    return verify_deployment(payload)


def command_belongs_to_run(arguments, run_id):
    script_names = {Path(value).name for value in arguments}
    worker = bool(script_names & {'run_node.py', 'compare_bench.py'}) or 'torch.distributed.run' in arguments
    explicit_id = any(value == '--run-id' and index + 1 < len(arguments) and arguments[index + 1] == run_id
                      for index, value in enumerate(arguments))
    owner_config = str(ROOT / 'run/scripts' / run_id / 'node-control/owner-config.json')
    owner = 'tilexr_compare_stage_node.py' in script_names and owner_config in arguments
    return (worker and explicit_id) or owner


def process_identity(pid, run_id):
    proc = Path('/proc') / str(pid)
    if not proc.exists():
        return dict(pid=pid, state='exited')
    try:
        arguments = [value.decode(errors='replace') for value in (proc / 'cmdline').read_bytes().split(b'\0') if value]
        fields = (proc / 'stat').read_text().rsplit(')', 1)[1].split()
        return dict(pid=pid, state='owned' if command_belongs_to_run(arguments, run_id) else 'unrelated',
                    start_ticks=int(fields[19]), process_name=(proc / 'comm').read_text().strip()[:60])
    except FileNotFoundError:
        return dict(pid=pid, state='exited' if not proc.exists() else 'unknown')
    except OSError:
        return dict(pid=pid, state='unknown')


def owned_processes(run_id):
    rows = []
    for directory in Path('/proc').iterdir():
        if directory.name.isdecimal():
            row = process_identity(int(directory.name), run_id)
            if row['state'] in ('owned', 'unknown') and row['pid'] != os.getpid():
                # 无法读取的任意系统进程不作为本轮未知 PID；只有记录过的 PID 才有归属义务。
                if row['state'] == 'owned':
                    rows.append(row)
    return rows


def owner(payload):
    base, control, output = paths(payload)
    state_path = control / 'node-owner.json'
    report = dict(status='failed', stage='owner_initialization', run_id=payload['run_id'],
                  commit=payload['commit'], node_rank=payload['node_rank'], owner_pid=os.getpid(),
                  forced_kill=False, npu_tests_run=False)
    report['owner_start_ticks'] = process_identity(os.getpid(), payload['run_id']).get('start_ticks')
    process = None
    def interrupted(signum, frame):
        raise InterruptedError('owner_signal_' + str(signum))
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, interrupted)
    checkpoint(state_path, report)
    try:
        assert occupancy(payload)['safe_to_use'], 'device_not_idle_before_ready'
        report.update(status='ready', stage='waiting_cluster_release')
        checkpoint(state_path, report)
        deadline = time.monotonic() + 180
        while not (control / 'launch-release.json').is_file():
            assert not (control / 'launch-abort.json').exists(), 'coordinated_launch_aborted'
            assert time.monotonic() < deadline, 'cluster_release_timeout'
            time.sleep(0.25)
        release = read_json(control / 'launch-release.json')
        assert release['run_id'] == payload['run_id'] and release['commit'] == payload['commit']
        assert not (control / 'launch-abort.json').exists(), 'coordinated_launch_aborted'
        assert occupancy(payload)['safe_to_use'], 'device_not_idle_at_release'
        assert not output.exists(), 'worker_output_already_exists'
        command = [PYTHON, '-B', str(base / 'source/scripts/clock_ab/run_node.py'), '--nnodes', str(payload['nnodes']),
            '--node-rank', str(payload['node_rank']), '--master', '141.61.54.180', '--port', str(payload['port']),
            '--run-id', payload['run_id'], '--output', str(output), '--cann-root', str(CANN),
            '--clock-site', str(base / 'clock/site'),
            '--backend-site', str(VALIDATION / 'dispatch-backend-weekly93/site'), '--toolchain-root', TOOLCHAIN,
            '--compare-tilexr', '--profile-kernels', '--warmup', str(payload['warmup']), '--iterations', str(payload['iterations']), '--lead-us', '200000',
            '--hccl-npu-socket-port-range', '31000-31127', '--execution-timeout', '900']
        if payload['reuse']:
            command.append('--reuse-calibration')
        with (control / 'worker-launch.log').open('xb') as log:
            process = subprocess.Popen(command, cwd=base / 'source', stdout=log, stderr=log, start_new_session=True)
            report.update(status='running', stage='worker', worker_launcher_pid=process.pid, npu_tests_run=True)
            report['worker_launcher_start_ticks'] = process_identity(process.pid, payload['run_id']).get('start_ticks')
            checkpoint(state_path, report)
            deadline = time.monotonic() + 1000
            while process.poll() is None:
                assert not (control / 'launch-abort.json').exists(), 'peer_failure_abort'
                assert time.monotonic() < deadline, 'node_owner_timeout'
                time.sleep(1)
            report.update(worker_launcher_exit_code=process.returncode,
                          status='passed' if process.returncode == 0 else 'failed', stage='completed')
    except BaseException as exc:
        report.update(status='failed', error_type=type(exc).__name__,
                      reason=str(exc)[:160] if isinstance(exc, AssertionError) else 'read_node_owner_log')
    finally:
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=75)
            except subprocess.TimeoutExpired:
                report.update(forced_kill=True, cleanup_unconfirmed=True)
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=10)
        report['live_owned_pids'] = [row['pid'] for row in owned_processes(payload['run_id'])]
        if report['live_owned_pids'] or report['forced_kill']:
            report['status'] = 'failed'
        checkpoint(state_path, report)
        checkpoint(control / 'owner-result.json', report)
    return report


def postflight(payload, ranks, owner_row):
    pids = {row['pid'] for row in ranks}
    pids.update(owner_row[key] for key in ('owner_pid', 'worker_launcher_pid') if key in owner_row)
    identities = [process_identity(pid, payload['run_id']) for pid in sorted(pids)]
    live = sorted({row['pid'] for row in identities if row['state'] == 'owned'} |
                  {row['pid'] for row in owned_processes(payload['run_id'])})
    unknown = [row['pid'] for row in identities if row['state'] == 'unknown']
    helper = dict(__name__='occupant_helpers', OWNED_PATHS=[])
    source = globals().get('OCCUPANT_SOURCE')
    if source is None:
        base, _, _ = paths(payload)
        source = (base / 'stage_support/inspect_occupants_node.py').read_text(encoding='utf-8')
    exec(compile(source, '<occupant_helpers>', 'exec'), helper)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        devices = list(pool.map(helper['inspect'], range(8)))
    occupants = {row['pid']:row for device in devices for row in device['processes']}
    current = [process_identity(pid, payload['run_id']) for pid in sorted(occupants)]
    complete = all(device['state'] in ('idle', 'busy') for device in devices)
    return dict(live_owned_pids=live, process_identity_unknown=unknown,
        occupancy_inspection_complete=complete,
        all_devices_idle=complete and all(device['state'] == 'idle' for device in devices),
        nonidle_devices=[device['device'] for device in devices if device['state'] != 'idle'],
        occupant_names=sorted({row.get('process_name', 'unavailable') for row in occupants.values()}),
        owned_occupant_pids=[row['pid'] for row in current if row['state'] == 'owned'],
        unknown_occupant_pids=[row['pid'] for row in current if row['state'] in ('unknown', 'exited')],
        busy_all_unrelated=bool(current) and all(row['state'] == 'unrelated' for row in current))


def main(payload):
    base, control, output = paths(payload)
    action = payload['action']
    report = dict(status='failed', action=action, run_id=payload.get('run_id'), commit=payload['commit'])
    try:
        if action == 'environment':
            report.update(environment(payload))
        elif action == 'occupancy':
            report.update(occupancy(payload))
        elif action == 'archive-state':
            archive = Path(payload['archive'])
            assert archive.parent == VALIDATION and archive.name.startswith('tilexr-transfer-')
            assert not archive.is_symlink()
            assert not archive.exists() or digest(archive) == payload['archive_sha256'], 'archive_path_collision'
            report.update(status='passed', archive_exists=archive.exists())
        elif action == 'install':
            report.update(install(payload))
        elif action == 'verify':
            report.update(verify_deployment(payload))
        elif action == 'start-owner':
            assert payload['nnodes'] in (1, 2, 8) and 0 <= payload['node_rank'] < payload['nnodes'] and isinstance(payload['reuse'], bool)
            assert not control.exists() and not output.exists(), 'run_paths_already_exist'
            control.mkdir(parents=True)
            config = control / 'owner-config.json'
            config.write_text(json.dumps(dict(payload, action='owner')), encoding='utf-8')
            with (control / 'owner-launch.log').open('xb') as log:
                process = subprocess.Popen(['python3', '-B', str(base / 'stage_support/tilexr_compare_stage_node.py'),
                    '--args-file', str(config)], cwd=base, stdout=log, stderr=log, start_new_session=True)
            report.update(status='passed', owner_pid=process.pid)
        elif action == 'owner':
            report.update(owner(payload))
        elif action == 'state':
            state = read_json(control / 'node-owner.json')
            report.update(status='passed', owner=state, done=read_json(control / 'owner-result.json'),
                          owner_process_state=process_identity(state['owner_pid'], payload['run_id'])['state']
                          if 'owner_pid' in state else 'not_started')
        elif action == 'release':
            state = read_json(control / 'node-owner.json')
            assert state.get('status') == 'ready' and state.get('run_id') == payload['run_id']
            identity = process_identity(state['owner_pid'], payload['run_id'])
            assert identity['state'] == 'owned' and identity['start_ticks'] == state['owner_start_ticks']
            assert not (control / 'launch-abort.json').exists()
            with (control / 'launch-release.json').open('x') as stream:
                json.dump(dict(run_id=payload['run_id'], commit=payload['commit']), stream)
            report['status'] = 'passed'
        elif action == 'abort':
            if control.is_dir():
                checkpoint(control / 'launch-abort.json', dict(run_id=payload['run_id'], commit=payload['commit']))
            report['status'] = 'passed'
        elif action == 'terminate-owned':
            groups = set()
            for row in owned_processes(payload['run_id']):
                try:
                    groups.add(os.getpgid(row['pid']))
                except ProcessLookupError:
                    pass
            groups.discard(os.getpgrp())
            for group in groups:
                try:
                    os.killpg(group, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            report.update(status='passed', owned_groups_signalled=len(groups))
        elif action == 'kill-owned':
            groups = set()
            for row in owned_processes(payload['run_id']):
                try:
                    groups.add(os.getpgid(row['pid']))
                except ProcessLookupError:
                    pass
            groups.discard(os.getpgrp())
            for group in groups:
                try:
                    os.killpg(group, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            report.update(status='passed', forced_kill=bool(groups), cleanup_unconfirmed=bool(groups))
        elif action == 'collect':
            state = read_json(control / 'node-owner.json')
            rows = [read_json(path) for path in sorted(output.glob('rank-*.json'))]
            assert all(row['run_id'] == payload['run_id'] and payload['node_rank'] * 8 <= row['rank'] < (payload['node_rank'] + 1) * 8 for row in rows)
            report.update(status='passed', owner=state, done=read_json(control / 'owner-result.json'),
                          worker_node=read_json(output / 'node-result.json'), ranks=rows,
                          postflight=postflight(payload, rows, state))
            log = control / 'worker-launch.log'
            if log.is_file():
                errors = [line[:240] for line in log.read_text(errors='replace').splitlines()
                          if re.search(r'RuntimeError|AssertionError|error:|undefined|failed', line)
                          and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)]
                report['error_excerpt'] = list(dict.fromkeys(errors[-3:]))
        else:
            raise AssertionError('unsupported_node_action')
    except BaseException as exc:
        report.update(status='failed', error_type=type(exc).__name__,
                      reason=str(exc)[:160] if isinstance(exc, AssertionError) else 'read_node_stage_log')
    return report


if __name__ == '__main__':
    options = globals().get('PAYLOAD')
    if options is None:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--args-file', type=Path, required=True)
        args = parser.parse_args()
        options = read_json(args.args_file)
    result = main(options)
    print(json.dumps(result))
    raise SystemExit(0 if result['status'] == 'passed' else 1)
