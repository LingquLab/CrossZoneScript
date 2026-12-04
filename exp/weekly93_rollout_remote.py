"""将已验证的同批次包分发到七机、安装和两卡验证，并并行构建 180 测试模块。"""
import concurrent.futures
import datetime
import json
from pathlib import Path
import shlex
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
HOSTS = ['141.61.54.176', '141.61.54.172', '141.61.54.168', '141.61.54.220',
         '141.61.54.216', '141.61.54.212', '141.61.54.208']


def main():
    receipt = ROOT / 'run/scripts/weekly93-rollout-result.json'
    assert not receipt.exists(), 'prior_weekly93_rollout_requires_inspection'
    install = json.loads((ROOT / 'run/scripts/weekly93-install180-result.json').read_text())
    collective = json.loads((ROOT / 'run/scripts/weekly93-collective-probe-result.json').read_text())
    prepare = json.loads((ROOT / 'run/scripts/weekly93-prepare-result.json').read_text())
    assert install['status'] == collective['status'] == prepare['status'] == 'passed'
    assert collective['probe_results'][0]['collective_passed'] and collective['all_two_devices_idle_after']
    assert install['cann_root'] == '/home/c00996840/pkg/cann-9.3.0'
    run_id = 'weekly93-rollout-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    folder = ROOT / 'run/scripts' / run_id
    folder.mkdir()
    report = dict(status='failed', phase='weekly93_cluster_rollout_and_native_build', run_id=run_id,
        log_dir=str(folder), source_host='141.61.54.180', controller_validation_passed=True,
        cann_root=install['cann_root'], arcvexa_tests_restarted=False)
    receipt.write_text(json.dumps(report, indent=2))
    packages = [{key:p[key] for key in ('name', 'path', 'bytes', 'sha256')} for p in prepare['packages']]

    def execute(host, source, label, timeout):
        argv = ['python3', '-B', '-']
        if host is not None:
            argv = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                '-o', 'StrictHostKeyChecking=accept-new', 'root@' + host, shlex.join(argv)]
        path = folder / (label + '-' + (host or '180') + '.log')
        with path.open('xb') as log:
            try:
                p = subprocess.run(argv, input=source.encode(), stdout=subprocess.PIPE, stderr=log, timeout=timeout)
                log.write(p.stdout)
                row = json.loads(p.stdout)
                row.update(host=host or '141.61.54.180', exit_code=p.returncode)
                if p.returncode:
                    row['status'] = 'failed'
                return row
            except Exception as exc:
                return dict(status='failed', host=host or '141.61.54.180',
                    error_type=type(exc).__name__, reason='read_saved_' + label + '_log')

    def node_packages(host, action):
        payload = dict(action=action, run_id=run_id, packages=packages)
        return execute(host, 'PAYLOAD=' + repr(payload) + '\n' + NODE_PACKAGE_SOURCE, action, 150)

    def rollout():
        data = dict(status='failed', preparations=[], copies=[], installations=[], collective_probes=[])
        with concurrent.futures.ThreadPoolExecutor(max_workers=7) as pool:
            data['preparations'] = list(pool.map(lambda h:node_packages(h, 'prepare'), HOSTS))
        tasks = [(row['host'], item) for row in data['preparations'] if row['status'] == 'passed' for item in row['missing']]
        def copy(task):
            host, item = task
            package = next(p for p in packages if p['name'] == item['name'])
            path = folder / ('copy-' + host + '-' + item['name'] + '.log')
            with path.open('xb') as log:
                try:
                    p = subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                        '-o', 'StrictHostKeyChecking=accept-new', package['path'], 'root@' + host + ':' + item['incoming']],
                        stdout=log, stderr=log, timeout=900)
                    return dict(host=host, name=item['name'], status='passed' if p.returncode == 0 else 'failed')
                except Exception as exc:
                    return dict(host=host, name=item['name'], status='failed', error_type=type(exc).__name__)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            data['copies'] = list(pool.map(copy, tasks))
        ready = [row['host'] for row in data['preparations'] if row['status'] == 'passed'
                 and all(r['status'] == 'passed' for r in data['copies'] if r['host'] == row['host'])]
        with concurrent.futures.ThreadPoolExecutor(max_workers=7) as pool:
            data['published'] = list(pool.map(lambda h:node_packages(h, 'publish'), ready))
        ready = [row['host'] for row in data['published'] if row['status'] == 'passed']
        payload = dict(prepare=prepare, reference_key_files_sha256=install['key_files_sha256'])
        def install_node(host):
            source = ('WEEKLY_NODE_HOST=' + repr(host) + '\nWEEKLY_NODE_PAYLOAD=' + repr(payload) + '\n' + INSTALL_SOURCE)
            return execute(host, source, 'install', 3200)
        with concurrent.futures.ThreadPoolExecutor(max_workers=7) as pool:
            data['installations'] = list(pool.map(install_node, ready))
        ready = [row['host'] for row in data['installations'] if row['status'] == 'passed'
                 and row.get('cann_root') == install['cann_root'] and row.get('key_files_sha256') == install['key_files_sha256']]
        probe_source = ('WEEKLY93_MODE=True\nWEEKLY_NODE_MODE=True\nWORKER_SOURCE=' + repr(COLLECTIVE_WORKER_SOURCE)
                        + '\nSTATUS_SOURCE=' + repr(STATUS_SOURCE) + '\n' + COLLECTIVE_SOURCE)
        with concurrent.futures.ThreadPoolExecutor(max_workers=7) as pool:
            data['collective_probes'] = list(pool.map(lambda h:execute(h, probe_source, 'collective', 900), ready))
        complete = len(ready) == len(data['collective_probes']) == 7 and all(r['status'] == 'passed' for r in data['collective_probes'])
        data.update(status='passed' if complete else 'failed', installed_hosts=len(ready) + 1,
                    runtime_validated_hosts=sum(r['status'] == 'passed' for r in data['collective_probes']) + 1)
        (folder / 'rollout-details.json').write_text(json.dumps(data, indent=2))
        return data

    build_source = ('WEEKLY93_MODE=True\nFOCUSED_BUILD_SOURCE=' + repr(FOCUSED_BUILD_SOURCE)
                    + '\nHOST_PATCH_SOURCE=' + repr(HOST_PATCH_SOURCE) + '\n' + BUILD_SOURCE)
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = {pool.submit(rollout):'rollout', pool.submit(execute, None, build_source, 'native-build', 3000):'native_build'}
            for future in concurrent.futures.as_completed(futures):
                key = futures[future]
                try:
                    report[key] = future.result()
                except Exception as exc:
                    report[key] = dict(status='failed', error_type=type(exc).__name__, reason='read_controller_phase_log')
                receipt.write_text(json.dumps(report, indent=2))
        report['status'] = 'passed' if all(report[k]['status'] == 'passed' for k in ('rollout', 'native_build')) else 'failed'
    except Exception as exc:
        report.update(status='failed', error_type=type(exc).__name__, reason='read_saved_rollout_log')
    receipt.write_text(json.dumps(report, indent=2))
    deployment = report.get('rollout', {})
    states = []
    for host in HOSTS:
        installed = next((r for r in deployment.get('installations', []) if r['host'] == host), {})
        probe = next((r for r in deployment.get('collective_probes', []) if r['host'] == host), {})
        row = dict(host=host, installation=installed.get('status', 'not_started'),
                   collective=probe.get('status', 'not_started'),
                   sdk_matches_180=installed.get('key_files_sha256') == install['key_files_sha256'])
        errors = [r for key in ('preparations', 'copies', 'published', 'installations', 'collective_probes')
                  for r in deployment.get(key, []) if r.get('host') == host and r['status'] != 'passed']
        if errors:
            row['reason'] = errors[0].get('reason', errors[0].get('error_type', 'read_node_log'))[:120]
        states.append(row)
    native = report.get('native_build', {})
    exported = {k:report[k] for k in ('status', 'phase', 'run_id', 'log_dir', 'cann_root', 'arcvexa_tests_restarted')}
    exported.update(hosts=states, installed_hosts=deployment.get('installed_hosts', 1),
        runtime_validated_hosts=deployment.get('runtime_validated_hosts', 1),
        native_build={k:native[k] for k in ('status', 'failed_stage', 'reason', 'error_type') if k in native})
    if native.get('status') == 'passed':
        exported['native_build'].update(clock_binary_sha256=native['clock']['binary_sha256'],
            backend_binary_sha256=native['backend']['binary_sha256'])
    else:
        exported['native_build']['error_excerpt'] = [line[:220] for line in native.get('error_excerpt', [])[:1]]
    print(json.dumps(exported))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
