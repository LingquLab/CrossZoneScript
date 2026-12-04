"""仅180的0、1卡验证HCCL公开UB_MEM建连流程，不改DeepEP或系统配置。"""
import datetime
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

ROOT = Path('/home/c00996840/ai/ArcVexa')
TOOL = ROOT / '.arcvexa/toolchains/gcc13'
CANN = Path('/home/Ascend/cann-9.2.0')


def occupancy(wait_seconds=0):
    inventory = dict(version=1, defaults=dict(devices=[0, 1], probe_timeout_seconds=12),
                     environments=[dict(name='hccl-ubmem-local', ssh='local')])
    p = subprocess.run([sys.executable, '-B', '-c', STATUS_SOURCE, '-', '--wait-timeout', str(wait_seconds), '--interval', '5'],
                       input=json.dumps(inventory).encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=wait_seconds+60)
    data = json.loads(p.stdout)
    devices = [dict(id=d['id'], state=d['state']) for e in data['environments'] for d in e['devices']]
    return dict(exit_code=p.returncode, safe_to_use=p.returncode == 0 and data.get('safe_to_use') is True
                and len(devices) == 2, devices=devices)


def main():
    receipt = ROOT / 'run/scripts/ep64-hccl-ubmem-probe-result.json'
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    if receipt.exists():
        prior = json.loads(receipt.read_text())
        old_folder = Path(prior['folder'])
        assert old_folder.parent == ROOT / '.arcvexa/probes' and old_folder.name.startswith('hccl-ubmem-')
        if globals().get('RESUME_COMM_OWNERSHIP', False):
            assert prior['failed_stage'] == 'two_rank_probe' and prior['device_probe_started'] is True
            assert len(prior['ranks']) == 2 and all(r.get('mapping_resolved') is True and r.get('error') == ''
                and r.get('destroy_channel') == 5 and r.get('destroy_comm') == 0 and r.get('finalize') == 0
                for r in prior['ranks'])
            assert len(prior['process_pids']) == 2 and all(not (Path('/proc') / str(pid)).exists() for pid in prior['process_pids'])
        elif globals().get('RESUME_ENDPOINT_DESCRIPTORS', False):
            assert prior['failed_stage'] == 'two_rank_probe' and prior['device_probe_started'] is True
            assert len(prior['ranks']) == 2 and all(r.get('last_stage') == 'acquire_ubmem_channel'
                and r.get('error') == 'acquire_ubmem_channel_exit_1' and r.get('cleanup_completed') is True
                for r in prior['ranks'])
            assert len(prior['process_pids']) == 2 and all(not (Path('/proc') / str(pid)).exists() for pid in prior['process_pids'])
        else:
            assert globals().get('RESUME_SECUREC_LINK', False), 'prior_probe_requires_read_only_inspection'
            assert prior['failed_stage'] == 'compile' and prior['device_probe_started'] is False and prior['ranks'] == []
            old_log = (old_folder / 'compile.log').read_text(errors='replace')
            assert 'undefined reference to `memset_s' in old_log
        receipt.rename(receipt.with_name('ep64-hccl-ubmem-probe-previous-' + stamp + '.json'))
    folder = ROOT / '.arcvexa/probes' / ('hccl-ubmem-' + stamp)
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    source = folder / 'probe.cpp'
    source.write_text(PROBE_SOURCE)
    binary = folder / 'probe'
    report = dict(status='failed', host='141.61.54.180', devices=[0, 1], device_probe_started=False,
                  ep64_restarted=False, dispatch_combine_kernels_run=False, folder=str(folder), ranks=[])
    stage = 'compile'
    processes = []
    streams = []
    try:
        env = dict(os.environ)
        env['LD_LIBRARY_PATH'] = str(TOOL / 'lib') + ':' + str(CANN / 'lib64') + ':' + env.get('LD_LIBRARY_PATH', '')
        securec = next((p for p in (CANN / 'lib64/libc_sec.so',
                                   Path('/usr/local/Ascend/driver/lib64/common/libc_sec.so')) if p.is_file()), None)
        assert securec is not None, 'securec_library_not_found'
        exported = subprocess.run(['nm', '-D', '--defined-only', str(securec)],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        assert exported.returncode == 0 and any(line.rsplit(None, 1)[-1].split('@')[0] == 'memset_s'
            for line in exported.stdout.decode().splitlines() if line.strip()), 'securec_memset_symbol_missing'
        report['securec_library'] = str(securec.resolve())
        command = [str(TOOL / 'bin/aarch64-conda-linux-gnu-c++'), '--sysroot=/', '-B/usr/lib64/', '-std=c++17',
                   '-I' + str(CANN / 'include'), '-I' + str(CANN / 'include/hcomm'), str(source), '-o', str(binary),
                   '-L' + str(TOOL / 'lib'), '-L' + str(CANN / 'lib64'), '-lhcomm', '-lascendcl', str(securec),
                   '-Wl,--allow-shlib-undefined', '-Wl,-rpath,' + str(CANN / 'lib64')]
        with (folder / 'compile.log').open('xb') as log:
            compiled = subprocess.run(command, env=env, stdout=log, stderr=log, timeout=90)
        report['compile_exit_code'] = compiled.returncode
        assert compiled.returncode == 0, 'compile_failed'
        stage = 'occupancy'
        report['before'] = occupancy(globals().get('WAIT_BEFORE_PROBE', 0))
        assert report['before']['safe_to_use'], 'device_busy_or_indeterminate_no_probe_started'
        stage = 'two_rank_probe'
        shell = ('source "$1" >/dev/null || exit $?; cann_home=$2; tool_lib=$3; shift 3; '
                 'export ASCEND_HOME_PATH="$cann_home" ASCEND_TOOLKIT_HOME="$cann_home"; '
                 'export LD_LIBRARY_PATH="$tool_lib:$cann_home/lib64:/usr/lib64:'
                 '/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${LD_LIBRARY_PATH:-}"; '
                 'exec "$@"')
        report['device_probe_started'] = True
        receipt.write_text(json.dumps(report, indent=2))
        for rank in range(2):
            out = (folder / ('rank-' + str(rank) + '.out')).open('xb')
            err = (folder / ('rank-' + str(rank) + '.log')).open('xb')
            streams.extend([out, err])
            proc = subprocess.Popen(['bash', '-c', shell, 'arcvexa-hccl-ubmem', str(CANN / 'set_env.sh'),
                                     str(CANN), str(TOOL / 'lib'), str(binary), str(rank), str(folder)],
                                    env=env, stdout=out, stderr=err, start_new_session=True)
            processes.append(proc)
            report['process_pids'] = [p.pid for p in processes]
            receipt.write_text(json.dumps(report, indent=2))
        deadline = time.monotonic() + 240
        while any(p.poll() is None for p in processes) and time.monotonic() < deadline:
            time.sleep(.2)
        assert all(p.poll() is not None for p in processes), 'probe_timeout'
    except Exception as error:
        report.update(failed_stage=stage, error_type=type(error).__name__, reason=str(error)[:180])
    finally:
        for proc in processes:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=5)
                except ProcessLookupError:
                    pass
        for stream in streams:
            stream.close()
        for rank, proc in enumerate(processes):
            text = (folder / ('rank-' + str(rank) + '.out')).read_text(errors='replace')
            row = dict(rank=rank, exit_code=proc.returncode)
            for line in text.splitlines():
                if line.startswith('{'):
                    try:
                        value = json.loads(line)
                        if value.get('probe') == 'hccl-ubmem':
                            row.update(value)
                    except ValueError:
                        pass
            report['ranks'].append(row)
        if report['device_probe_started']:
            report['after'] = occupancy(30)
        passed = len(report['ranks']) == 2 and all(r.get('status') == 'passed' and r.get('exit_code') == 0
            and r.get('mapping_resolved') and r.get('cleanup_completed') for r in report['ranks'])
        if passed and report.get('after', {}).get('safe_to_use'):
            report['status'] = 'passed'
        else:
            report.setdefault('failed_stage', stage)
        errors = []
        for path in [folder / 'compile.log', *sorted(folder.glob('rank-*.log'))]:
            if path.is_file():
                errors.extend(line[:300] for line in path.read_text(errors='replace').splitlines()
                              if re.search(r'error:|Error|undefined reference|cannot find|not found|probe rank=', line)
                              and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I))
        report['error_excerpt'] = list(dict.fromkeys(errors))[-6:]
        receipt.write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
