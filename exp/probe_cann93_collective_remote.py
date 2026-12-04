"""有界两卡基础 HCCL 对照诊断；先 9.3，后以 9.2 检查同卡功能。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
PYTHON = '/home/anaconda3/envs/arc-vexa/bin/python'
TOOL = '/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13'
WEEKLY93_MODE = globals().get('WEEKLY93_MODE', False)
WEEKLY_NODE_MODE = globals().get('WEEKLY_NODE_MODE', False)


def tail(path, limit=4194304):
    with path.open('rb') as stream:
        stream.seek(max(0, path.stat().st_size - limit))
        return stream.read(limit).decode(errors='replace')


def main():
    receipt = ROOT / ('run/scripts/weekly93-collective-probe-result.json' if WEEKLY93_MODE else 'run/scripts/cann93-collective-probe-result.json')
    assert not receipt.exists(), 'prior_collective_probe_requires_inspection'
    output = ROOT / 'run' / (('weekly93-collective-probe-' if WEEKLY93_MODE else 'cann93-collective-probe-') + datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
    output.mkdir()
    worker = output / 'collective_worker.py'
    worker.write_text(WORKER_SOURCE)
    checker = output / 'check_npu_status.py'
    checker.write_text(STATUS_SOURCE)
    result = dict(status='failed', phase='weekly93_base_collective_validation' if WEEKLY93_MODE else 'cann93_base_collective_diagnostic', output=str(output),
        devices=[0, 1], probe_results=[], npu_tests_run=False, processes_terminated=False)

    def occupancy(wait):
        inventory = dict(version=1, defaults=dict(devices=[0, 1], probe_timeout_seconds=12),
                         environments=[dict(name='collective-two-local', ssh='local')])
        p = subprocess.run(['python3', '-B', str(checker), '-', '--wait-timeout', str(wait), '--interval', '5'],
            input=json.dumps(inventory).encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=wait + 60)
        row = json.loads(p.stdout)
        return dict(safe_to_use=p.returncode == 0 and row.get('safe_to_use') is True,
                    devices=[dict(id=d['id'], state=d['state']) for e in row['environments'] for d in e['devices']])

    try:
        cases = [('cann93', '/mnt/share/chenxu/cann-9.3.0'), ('cann92_control', '/home/Ascend/cann-9.2.0')]
        if WEEKLY93_MODE:
            name = 'weekly93-install-node-result.json' if WEEKLY_NODE_MODE else 'weekly93-install180-result.json'
            install = json.loads((ROOT / 'run/scripts' / name).read_text())
            assert install['status'] == 'passed' and install['toolkit_installed'] and install['ops_installed']
            assert install['cann_root'] == '/home/c00996840/pkg/cann-9.3.0'
            library = Path(install['cann_root']) / 'lib64/libhcomm.so'
            assert hashlib.sha256(library.read_bytes()).hexdigest() == install['key_files_sha256']['lib64/libhcomm.so']
            cases = [('weekly93', install['cann_root'])]
        result['preflight'] = occupancy(120)
        assert result['preflight']['safe_to_use'], 'two_devices_busy_or_unknown'
        kernels = []
        for root in [Path(cann) for _, cann in cases]:
            found = set()
            for pattern in ('lib64/*/libccl_kernel.so', 'aarch64-linux/lib64/*/libccl_kernel.so',
                            'lib64/*/*/libccl_kernel.so', 'aarch64-linux/lib64/*/*/libccl_kernel.so'):
                found.update(p.resolve() for p in root.glob(pattern) if p.is_file())
            for path in sorted(found)[:16]:
                raw = path.read_bytes()
                kernels.append(dict(path=str(path), bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                    has_uniqueid_ext_header_check=b'uniqueId ext header mismatch' in raw))
        result['sdk_aicpu_kernel_candidates'] = kernels
        for label, cann in cases:
            before = occupancy(0)
            assert before['safe_to_use'], 'devices_not_idle_before_' + label
            folder = output / label
            folder.mkdir()
            port = 29791 if WEEKLY93_MODE else (29785 if label == 'cann93' else 29786)
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', port))
            libs = TOOL + '/lib:/home/anaconda3/envs/arc-vexa/lib:' + cann + '/lib64'
            libs += ':/usr/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common'
            command = ['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"',
                'hccl-minimal', cann + '/set_env.sh', 'env', 'ASCEND_HOME_PATH=' + cann,
                'ASCEND_TOOLKIT_HOME=' + cann, 'ASCEND_OPP_PATH=' + cann + '/opp', 'ASCEND_AICPU_PATH=' + cann,
                'LD_LIBRARY_PATH=' + libs, 'PYTHONPATH=', PYTHON, '-B', '-m', 'torch.distributed.run',
                '--nnodes=1', '--nproc-per-node=2', '--node-rank=0', '--master-addr=127.0.0.1',
                '--master-port=' + str(port), '--max-restarts=0', str(worker), '--output', str(folder)]
            row = dict(profile=label, cann_root=cann, before=before, timed_out=False, forced_kill=False)
            result['probe_results'].append(row)
            result['npu_tests_run'] = True
            with (folder / 'torchrun.log').open('xb') as log:
                process = subprocess.Popen(command, stdout=log, stderr=log, cwd=folder, start_new_session=True)
                row['torchrun_pid'] = process.pid
                receipt.write_text(json.dumps(result, indent=2))
                try:
                    code = process.wait(timeout=240)
                except subprocess.TimeoutExpired:
                    row['timed_out'] = True
                    result['processes_terminated'] = True
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        code = process.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        row['forced_kill'] = True
                        os.killpg(process.pid, signal.SIGKILL)
                        code = process.wait(timeout=10)
                row['torchrun_exit_code'] = code
            ranks = [json.loads(p.read_text()) for p in folder.glob('rank-*.json')]
            row['ranks'] = ranks
            row['collective_passed'] = code == 0 and not row['timed_out'] and len(ranks) == 2 and all(r['status'] == 'passed' and r['cleanup_completed'] for r in ranks)
            row['after'] = occupancy(0)
            lines = tail(folder / 'torchrun.log').splitlines()
            errors = [line[:400] for line in lines if re.search(r'Error|Exception|ERROR|failed|uniqueId ext|magic\[', line)
                and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)]
            row['error_excerpt'] = list(dict.fromkeys(errors[:3] + errors[-2:]))
            device_errors = []
            for rank in ranks:
                pid = rank['pid']
                rank['process_still_present'] = (Path('/proc') / str(pid)).exists()
                for base in (Path('/root/ascend/log/debug/device-' + str(rank['rank'])),
                             Path('/root/ascend/log/run/device-' + str(rank['rank']))):
                    for path in sorted(base.glob('device-' + str(pid) + '_*'))[-2:]:
                        if path.is_file():
                            device_errors.extend(line[:500] for line in tail(path).splitlines()
                                if '[ERROR]' in line and any(word in line for word in ('HCCL', 'ParsePackData', 'AicpuChannel', 'uniqueId')))
            row['device_error_excerpt'] = list(dict.fromkeys(device_errors))[:6]
            receipt.write_text(json.dumps(result, indent=2))
            assert not row['timed_out'] and not row['forced_kill'], 'probe_process_timeout_cleanup_unconfirmed'
            assert row['after']['safe_to_use'], 'device_occupancy_not_idle_after_probe'
            assert len(ranks) == 2 and not any(r['process_still_present'] for r in ranks), 'rank_process_exit_unconfirmed'
            if WEEKLY93_MODE:
                assert row['collective_passed'], 'weekly93_base_collective_failed'
                assert all(Path(lib['path']).resolve().is_relative_to(Path(cann).resolve())
                           for rank in ranks for lib in rank['loaded_libraries']), 'weekly93_runtime_library_mismatch'
        result.update(status='passed', inspection_complete=True,
            diagnostic_only=not WEEKLY93_MODE, all_two_devices_idle_after=result['probe_results'][-1]['after']['safe_to_use'])
    except Exception as exc:
        result.update(status='failed', error_type=type(exc).__name__,
            reason=str(exc)[:160] if isinstance(exc, AssertionError) else 'read_saved_collective_probe_log')
    receipt.write_text(json.dumps(result, indent=2))
    if WEEKLY93_MODE and result['status'] != 'passed':
        exported = {k:result[k] for k in ('status', 'phase', 'output', 'reason', 'error_type', 'npu_tests_run') if k in result}
        exported['probes'] = [dict(profile=row['profile'], collective_passed=row.get('collective_passed'),
            torchrun_exit_code=row.get('torchrun_exit_code'),
            rank_stages=[r['stage'] for r in row.get('ranks', [])],
            cleanup_completed=sum(r.get('cleanup_completed') is True for r in row.get('ranks', [])),
            idle_after=row.get('after', {}).get('safe_to_use'),
            errors=row.get('error_excerpt', [])[:1], device_errors=row.get('device_error_excerpt', [])[:2])
            for row in result['probe_results']]
    else:
        exported = result
    print(json.dumps(exported))
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
