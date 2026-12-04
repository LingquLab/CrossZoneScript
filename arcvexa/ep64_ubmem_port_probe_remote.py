"""在180的显式设备0复现UB_MEM端口查询，保持上游代码和环境默认值不变。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

ROOT = Path('/home/c00996840/ai/ArcVexa')
TOOL = ROOT / '.arcvexa/toolchains/gcc13'


def occupancy():
    inventory = dict(version=1, defaults=dict(devices=[0], probe_timeout_seconds=12),
                     environments=[dict(name='ubmem-probe-local', ssh='local')])
    p = subprocess.run([sys.executable, '-B', '-c', STATUS_SOURCE, '-'],
                       input=json.dumps(inventory).encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    result = json.loads(p.stdout)
    return dict(exit_code=p.returncode, safe_to_use=p.returncode == 0 and result.get('safe_to_use') is True,
                devices=[dict(id=d['id'], state=d['state']) for e in result['environments'] for d in e['devices']])


def main():
    receipt = ROOT / 'run/scripts/ep64-ubmem-port-probe-result.json'
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    prior = None
    if receipt.exists():
        assert RESUME_COMPILE_INSPECTED, 'prior_probe_requires_inspection_no_replay'
        prior = json.loads(receipt.read_text())
        assert prior['failed_stage'] == 'compile' and prior['device_probe_started'] is False
        assert len(prior['probes']) == 2 and all(r['executed'] is False for r in prior['probes'])
        assert prior['probes'][0]['label'] == 'candidate92' and prior['probes'][0]['compile_exit_code'] == 0
        assert prior['probes'][1]['label'] == 'existing91T560' and prior['probes'][1]['compile_exit_code'] == 1
        assert Path(prior['folder']).parent == ROOT / '.arcvexa/probes'
        assert (Path(prior['folder']) / 'probe.cpp').read_text() == PROBE_SOURCE
        receipt.rename(receipt.with_name('ep64-ubmem-port-probe-previous-' + stamp + '.json'))
    folder = ROOT / '.arcvexa/probes' / ('ubmem-listen-' + stamp)
    folder.mkdir(parents=True, exist_ok=False)
    source = folder / 'probe.cpp'
    source.write_text(PROBE_SOURCE)
    report = dict(status='failed', host='141.61.54.180', devices=[0], probes=[],
                  kernel_tests_run=False, ep64_restarted=False, device_probe_started=False, folder=str(folder))
    stage = 'compile'
    try:
        if prior is not None:
            row = dict(prior['probes'][0])
            row.update(binary=str(Path(prior['folder']) / 'candidate92'),
                       reused_compile=True, log=str(folder / 'candidate92.log'))
            report['probes'].append(row)
            old_lib = Path('/home/00949074/cann/cann-9.1.T560/aarch64-linux/lib64/libhcomm.so')
            p = subprocess.run(['nm', '-D', '--defined-only', str(old_lib)],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
            assert p.returncode == 0
            names = {line.rsplit(None, 1)[-1].split('@')[0] for line in p.stdout.decode().splitlines() if line.strip()}
            required = {'HcommEndpointGetDescNum', 'HcommEndpointGetDescs', 'HcommEndpointGetListenPort'}
            with old_lib.open('rb') as f:
                digest = hashlib.file_digest(f, 'sha256').hexdigest()
            report['older_sdk_inspection'] = dict(library=str(old_lib), sha256=digest,
                missing_symbols=sorted(required - names), missing_header_declarations=['HcommEndpointGetDescNum', 'HcommEndpointGetDescs'],
                executed=False, reason='enumeration_contract_unverified_no_guessed_declarations')
        for label, cann in ([] if prior is not None else [('candidate92', '/home/Ascend/cann-9.2.0'),
                            ('existing91T560', '/home/00949074/cann/cann-9.1.T560')]):
            binary = folder / label
            env = dict(os.environ)
            env['LD_LIBRARY_PATH'] = str(TOOL / 'lib') + ':' + env.get('LD_LIBRARY_PATH', '')
            command = [str(TOOL / 'bin/aarch64-conda-linux-gnu-c++'), '--sysroot=/', '-B/usr/lib64/',
                       '-std=c++17', '-I' + cann + '/include', str(source), '-o', str(binary),
                       '-L' + str(TOOL / 'lib'), '-L' + cann + '/lib64', '-lhcomm', '-lascendcl',
                       '-Wl,--allow-shlib-undefined', '-Wl,-rpath,' + cann + '/lib64']
            row = dict(label=label, cann_root=cann, binary=str(binary), log=str(folder / (label + '.log')), executed=False)
            with Path(row['log']).open('xb') as log:
                p = subprocess.run(command, env=env, stdout=log, stderr=log, timeout=60)
            row['compile_exit_code'] = p.returncode
            report['probes'].append(row)
            assert p.returncode == 0, 'probe_compile_failed_read_saved_log'
        for row in report['probes']:
            stage = 'occupancy_before_' + row['label']
            row['before'] = occupancy()
            assert row['before']['safe_to_use'], 'device0_busy_or_indeterminate_no_probe'
            stage = 'probe_' + row['label']
            cann = row['cann_root']
            shell = ('source "$1" >/dev/null || exit $?; cann_home=$2; tool_lib=$3; shift 3; '
                     'export ASCEND_HOME_PATH="$cann_home" ASCEND_TOOLKIT_HOME="$cann_home"; '
                     'export LD_LIBRARY_PATH="$tool_lib:$cann_home/lib64:/usr/lib64:'
                     '/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${LD_LIBRARY_PATH:-}"; '
                     'exec "$@"')
            report['device_probe_started'] = True
            receipt.write_text(json.dumps(report, indent=2))
            with Path(row['log']).open('ab') as log:
                p = subprocess.Popen(['bash', '-c', shell, 'arcvexa-ubmem-probe', cann + '/set_env.sh',
                    cann, str(TOOL / 'lib'), row['binary']], stdout=subprocess.PIPE, stderr=log,
                    start_new_session=True)
                try:
                    data, _ = p.communicate(timeout=45)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGTERM)
                    try:
                        p.communicate(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(p.pid, signal.SIGKILL)
                        p.communicate(timeout=5)
                    raise
                log.write(data)
            row.update(executed=True, exit_code=p.returncode)
            row['result'] = json.loads(data)
            row['after'] = occupancy()
            assert p.returncode == 0 and row['after']['safe_to_use'], 'probe_failed_or_device_not_idle_read_receipt'
        report['status'] = 'passed'
    except Exception as error:
        report.update(failed_stage=stage, error_type=type(error).__name__, reason=str(error)[:180])
    finally:
        if report['device_probe_started']:
            report['final_occupancy'] = occupancy()
        receipt.write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
