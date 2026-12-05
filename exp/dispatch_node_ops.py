"""EP64 A/B 节点：不覆盖既有产物，校验发布文件并只读采集结果。"""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile

ROOT = Path('/home/c00996840/ai/exp')
VALIDATION = ROOT / '.exp-validation'
WEEKLY93_MODE = globals().get('WEEKLY93_MODE', False)
BACKEND_NAME = 'dispatch-backend-weekly93' if WEEKLY93_MODE else 'dispatch-backend'
CLOCK_NAME = 'clock-focused-weekly93-cxx17' if WEEKLY93_MODE else 'clock-focused-cxx17'
CANN = Path('/home/c00996840/pkg/cann-9.3.0' if WEEKLY93_MODE else '/home/Ascend/cann-9.2.0')
TOOL = Path('/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13')
PYTHON = '/home/anaconda3/envs/arc-vexa/bin/python'


def verify_failed_run_exit(output, run_id, proc_root=Path('/proc'), expected_stage='construct_ep_buffer'):
    owner = json.loads((output / 'node-owner.json').read_text())
    done = json.loads((output / 'node-result.json').read_text())
    rows = [json.loads(p.read_text()) for p in output.glob('rank-*.json')]
    assert owner['run_id'] == done['run_id'] == run_id
    assert owner['node_rank'] == done['node_rank']
    assert done['status'] == 'failed' and not done['forced_kill']
    assert len(rows) == 8 and all(r['run_id'] == run_id and r['stage'] == expected_stage and not r['samples'] for r in rows)
    if expected_stage == 'init_communication_groups':
        assert all('HcclChannelAcquire' in r.get('error', '') and all(r['cleanup'].get(key) is True for key in
            ('device_synchronized', 'reference_group_destroyed', 'default_group_destroyed')) for r in rows)
    assert {r['rank'] for r in rows} == set(range(owner['node_rank'] * 8, (owner['node_rank'] + 1) * 8))
    pids = {r['pid'] for r in rows} | {owner['torchrun_pid']}
    if owner.get('owner_pid'):
        pids.add(owner['owner_pid'])
    for pid in pids:
        proc = proc_root / str(pid)
        if not proc.exists():
            continue
        try:
            command = (proc / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
            cwd = (proc / 'cwd').resolve(strict=True)
        except FileNotFoundError:
            assert not proc.exists(), 'recorded_process_identity_unconfirmed'
            continue
        assert run_id not in command and cwd != VALIDATION / run_id, 'previous_owned_process_still_present'
    return dict(status='passed', recorded_pids_checked=len(pids), live_owned_pids=[],
                previous_cleanup_completed=sum(r.get('cleanup_completed') is True for r in rows))


def verify_preworker_exit(output, run_id, proc_root=Path('/proc')):
    done = json.loads((output / 'node-result.json').read_text())
    owner_path = output / 'node-owner.json'
    owner = json.loads(owner_path.read_text()) if owner_path.is_file() else {}
    assert done['run_id'] == run_id and done['status'] == 'failed' and done['forced_kill'] is False
    assert not list(output.glob('rank-*.json')), 'prior_worker_effects_require_inspection'
    assert not owner or owner['run_id'] == run_id
    pids = {row[key] for row in (owner, done) for key in ('owner_pid', 'torchrun_pid') if key in row}
    for pid in pids:
        proc = proc_root / str(pid)
        if not proc.exists():
            continue
        try:
            command = (proc / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
            cwd = (proc / 'cwd').resolve(strict=True)
        except FileNotFoundError:
            assert not proc.exists(), 'prior_process_identity_unknown'
            continue
        assert run_id not in command and cwd != VALIDATION / run_id, 'prior_owned_process_still_present'
    return dict(status='passed', ranks_reported=0, live_owned_pids=[], recorded_pids_checked=len(pids))


def main():
    action = PAYLOAD['action']
    report = dict(status='failed', action=action, npu_tests_run=False)
    try:
        base = Path(PAYLOAD['base'])
        assert base.parent == VALIDATION and base.name.startswith('dispatch-ab-ep64-')
        if action in ('prepare', 'install'):
            assert not ROOT.is_symlink() and not VALIDATION.is_symlink()
            clock, backend = PAYLOAD['clock'], PAYLOAD['backend']
            assert subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], timeout=15).decode().strip() == clock['commit']
            assert not subprocess.check_output(['git', '-C', str(ROOT), 'status', '--porcelain'], timeout=15).strip()
            for relative, digest in clock['source_files_sha256'].items():
                assert hashlib.sha256((ROOT / relative).read_bytes()).hexdigest() == digest, 'pr_source_hash_mismatch'
            clock_binary = Path(clock['binary'])
            assert clock_binary.parent == VALIDATION / CLOCK_NAME / 'site/exp_clock_pr1'
            def verify_clock():
                assert hashlib.sha256(clock_binary.read_bytes()).hexdigest() == clock['binary_sha256'], 'clock_binary_hash_mismatch'
                for name in ('clock_align.py', 'timer.py'):
                    assert hashlib.sha256((clock_binary.parent / 'mega' / name).read_bytes()).hexdigest() == clock['source_files_sha256']['deep_gemm/mega/' + name]
            if not WEEKLY93_MODE or PAYLOAD['controller']:
                verify_clock()
            if WEEKLY93_MODE and clock_binary.is_file():
                verify_clock()
            hcomm_hash = '4d0e1ab682caf161d62d86ca59bcb59161c50397b21b29fe5868a841694bea50' if WEEKLY93_MODE else 'a84d76e3d408cfcdbff2662823cd3b049b7ea638eb8ed421f22f052efb46d6c8'
            assert hashlib.sha256((CANN / 'lib64/libhcomm.so').read_bytes()).hexdigest() == hcomm_hash, 'hcomm_library_mismatch'
            if action == 'prepare':
                assert not base.exists(), 'existing_run_deployment_inspect_first'
                if not PAYLOAD['controller']:
                    if WEEKLY93_MODE and (VALIDATION / BACKEND_NAME).exists():
                        native = list((VALIDATION / BACKEND_NAME / 'site/deep_ep').glob('_C.*.so'))
                        assert len(native) == 1 and hashlib.sha256(native[0].read_bytes()).hexdigest() == backend['binary_sha256'], 'existing_backend_hash_mismatch'
                    else:
                        assert not (VALIDATION / BACKEND_NAME).exists(), 'existing_backend_inspect_first'
                report.update(status='passed', pr_source_verified=True, clock_verified=not WEEKLY93_MODE or PAYLOAD['controller'])
            else:
                archive = Path(PAYLOAD['archive'])
                assert archive.parent == VALIDATION and archive.name.startswith('dispatch-ab-ep64-transfer-')
                assert hashlib.sha256(archive.read_bytes()).hexdigest() == PAYLOAD['archive_sha256']
                if not PAYLOAD['controller']:
                    with tarfile.open(archive) as package:
                        for member in package:
                            relative = PurePosixPath(member.name)
                            assert member.isfile() and not relative.is_absolute() and '..' not in relative.parts
                            assert member.name in PAYLOAD['digests'], 'unexpected_archive_member'
                            target = VALIDATION.joinpath(*relative.parts)
                            target.parent.mkdir(parents=True, exist_ok=True)
                            if WEEKLY93_MODE and target.is_file() and not target.is_symlink():
                                assert hashlib.sha256(target.read_bytes()).hexdigest() == PAYLOAD['digests'][member.name], 'existing_artifact_hash_mismatch'
                                continue
                            assert not target.exists() and not target.is_symlink(), 'would_overwrite_existing_file'
                            with package.extractfile(member) as source, target.open('xb') as output:
                                while True:
                                    chunk = source.read(1048576)
                                    if not chunk:
                                        break
                                    output.write(chunk)
                for relative, digest in PAYLOAD['digests'].items():
                    file = VALIDATION / relative
                    assert not file.is_symlink() and file.is_file()
                    assert hashlib.sha256(file.read_bytes()).hexdigest() == digest, 'deployed_file_hash_mismatch'
                verify_clock()
                native = list((VALIDATION / BACKEND_NAME / 'site/deep_ep').glob('_C.*.so'))
                assert len(native) == 1 and hashlib.sha256(native[0].read_bytes()).hexdigest() == backend['binary_sha256']
                libs = str(TOOL / 'lib') + ':/home/anaconda3/envs/arc-vexa/lib:' + str(CANN / 'lib64')
                libs += ':/usr/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common'
                site = str(VALIDATION / BACKEND_NAME / 'site') + ':' + str(VALIDATION / CLOCK_NAME / 'site')
                probe = ('import deep_ep; from exp_clock_pr1 import _C; '
                         'from exp_clock_pr1.mega.clock_align import ClockAlign; '
                         'assert ' + repr('/' + BACKEND_NAME + '/site/') + ' in deep_ep.__file__; '
                         'assert callable(ClockAlign) and _C._clock_align_mailbox_bytes==128; print("imports_passed")')
                if WEEKLY93_MODE:
                    probe = ('import pathlib; from dispatch_ab_bench import loaded_runtime_libraries; '
                             + probe.replace('print("imports_passed")', 'loaded_runtime_libraries(pathlib.Path(' + repr(str(CANN)) + ')); print("imports_passed")'))
                if PAYLOAD.get('collective_only'):
                    site = ''
                    probe = ('import pathlib,torch,torch_npu; '
                        'libs={line.split()[-1] for line in pathlib.Path("/proc/self/maps").read_text().splitlines() '
                        'if line.split()[-1].startswith("/") and any(n in line.split()[-1] for n in '
                        '("libhccl.so","libhcomm.so","libascendcl.so","libruntime.so"))}; '
                        'assert libs and all(pathlib.Path(p).resolve().is_relative_to(pathlib.Path(' + repr(str(CANN)) + ').resolve()) for p in libs); '
                        'print("torch_only_import_passed")')
                p = subprocess.run(['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"',
                    'dispatch-import', str(CANN / 'set_env.sh'), 'env', 'ASCEND_HOME_PATH=' + str(CANN),
                    'ASCEND_OPP_PATH=' + str(CANN / 'opp'), 'ASCEND_AICPU_PATH=' + str(CANN),
                    'ASCEND_TOOLKIT_HOME=' + str(CANN), 'LD_LIBRARY_PATH=' + libs, 'PYTHONPATH=' + site,
                    PYTHON, '-B', '-c', probe], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90, cwd=base)
                (base / 'deployment-import.log').write_bytes(p.stdout + p.stderr)
                assert p.returncode == 0, 'backend_or_clock_import_failed_read_node_log'
                report.update(status='passed', import_passed=True, files_verified=len(PAYLOAD['digests']))
        elif action == 'verify_pair34_channel_exit':
            assert WEEKLY93_MODE
            run_id = 'dispatch-ab-ep64-weekly93-business16-pair34-20261205_114006'
            report.update(verify_failed_run_exit(ROOT / 'run' / run_id, run_id, expected_stage='init_communication_groups'))
        elif action == 'verify_pair34_never_launched':
            assert WEEKLY93_MODE
            run_id = PAYLOAD['previous_run_id']
            assert run_id == 'dispatch-ab-ep64-weekly93-business16-pair34-20261205_112640'
            output = ROOT / 'run' / run_id
            assert not (output / 'node-owner.json').exists() and not (output / 'node-result.json').exists()
            assert not (output / 'torchrun.log').exists() and not list(output.glob('rank-*.json'))
            report.update(status='passed', previous_workers_never_launched=True, ranks_reported=0)
        elif action == 'verify_pair34_preworker_exit':
            assert WEEKLY93_MODE
            run_id = PAYLOAD.get('previous_run_id', 'dispatch-ab-ep64-weekly93-business16-pair34-20261205_111303')
            assert run_id in ('dispatch-ab-ep64-weekly93-business16-pair34-20261205_111303',
                              'dispatch-ab-ep64-weekly93-business16-pair34-20261205_112300')
            output = ROOT / 'run' / run_id
            report.update(verify_preworker_exit(output, run_id))
        elif action == 'verify_failed_ep64_exit':
            assert WEEKLY93_MODE
            run_id = 'dispatch-ab-ep64-weekly93-20261205_021739'
            report.update(verify_failed_run_exit(ROOT / 'run' / run_id, run_id))
        elif action == 'verify_previous_exit':
            run_id = PAYLOAD['previous_run_id']
            assert WEEKLY93_MODE and re.fullmatch(r'dispatch-ab-ep64-weekly93-[0-9_]+', run_id)
            output = ROOT / 'run' / run_id
            assert not list(output.glob('rank-*.json')), 'previous_rank_effects_require_inspection'
            owner_path = output / 'node-owner.json'
            owner = json.loads(owner_path.read_text()) if owner_path.is_file() else {}
            pid = owner.get('torchrun_pid')
            present = isinstance(pid, int) and (Path('/proc') / str(pid)).exists()
            if present:
                command = (Path('/proc') / str(pid) / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
                assert run_id not in command, 'previous_owned_torchrun_still_present'
            report.update(status='passed', previous_rank_results=0, recorded_pid_present=present,
                          previous_owned_torchrun_present=False)
        elif action in ('launch_state', 'release_launch', 'abort_launch'):
            assert WEEKLY93_MODE
            output = ROOT / 'run' / base.name
            owner_path, done_path = output / 'node-owner.json', output / 'node-result.json'
            owner = json.loads(owner_path.read_text()) if owner_path.is_file() else {}
            done = json.loads(done_path.read_text()) if done_path.is_file() else {}
            if action == 'release_launch':
                assert owner.get('status') == 'ready' and not done, 'node_not_ready_for_release'
                release = output / 'launch-release.json'
                assert not release.exists() and not (base / 'launch-abort.json').exists()
                temporary = output / 'launch-release.tmp'
                temporary.write_text(json.dumps(dict(run_id=base.name)))
                temporary.replace(release)
            elif action == 'abort_launch':
                temporary = base / 'launch-abort.tmp'
                temporary.write_text(json.dumps(dict(run_id=base.name, reason='cluster_launch_failed')))
                temporary.replace(base / 'launch-abort.json')
            report.update(status='passed', ready=owner.get('status') == 'ready' and not done,
                          node_status=done.get('status', owner.get('status')), node_reason=done.get('reason'))
        elif action == 'occupancy':
            inventory = dict(version=1, defaults=dict(devices=list(range(8)), probe_timeout_seconds=12),
                             environments=[dict(name='dispatch-ep64-local', ssh='local')])
            p = subprocess.run(['python3', '-B', str(base / 'check_npu_status.py'), '-'],
                input=json.dumps(inventory).encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=55)
            data = json.loads(p.stdout)
            devices = [dict(id=d['id'], state=d['state']) for e in data['environments'] for d in e['devices']]
            report.update(status='passed', safe_to_use=p.returncode == 0 and data.get('safe_to_use') is True
                          and {d['id'] for d in devices} == set(range(8)), devices=devices)
        elif action == 'collect':
            run_id, index = PAYLOAD['run_id'], PAYLOAD['node_rank']
            pattern = r'dispatch-ab-ep64-weekly93-(?:(?:collective(?:16)?|business16(?:-pair(?:12|34|56|78))?|business32-group(?:1234|5678))-)?[0-9_]+' if WEEKLY93_MODE else r'dispatch-ab-ep64-[0-9_]+'
            assert re.fullmatch(pattern, run_id) and 0 <= index < 8
            output = ROOT / 'run' / run_id
            rows = [json.loads(p.read_text()) for p in output.glob('rank-*.json')]
            assert all(index * 8 <= row['rank'] < index * 8 + 8 and row['run_id'] == run_id for row in rows)
            report.update(status='passed', ranks=rows)
            log = output / 'torchrun.log'
            if log.is_file():
                errors = [line[:300] for line in log.read_text(errors='replace').splitlines()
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
