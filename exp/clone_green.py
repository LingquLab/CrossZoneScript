"""在绿区 Windows 和八台服务器固定克隆 exp PR #1，不启动 NPU。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
from clone_common import prepare

HOSTS = ['141.61.54.180', '141.61.54.176', '141.61.54.172', '141.61.54.168',
         '141.61.54.220', '141.61.54.216', '141.61.54.212', '141.61.54.208']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数文件，默认无；仅接受空对象')
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    base = Path.cwd()
    context = json.loads((base / 'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    key = next((p for p in (Path(context['private_key_path']).parent / 'npass_id_rsa',
                           base / 'npass_id_rsa', Path.home() / '.ssh/npass_id_rsa',
                           Path.home() / 'npass_id_rsa') if p.is_file()), None)
    assert key is not None, 'authorized_key_not_found'
    env = dict(os.environ)
    env['PATH'] = str(Path(context['ssh']).parent) + os.pathsep + env.get('PATH', '')
    code = Path(__file__).with_name('clone_common.py').read_bytes()

    def remote(host):
        log_path = base / ('exp-clone-' + host + '.log')
        with log_path.open('wb') as log:
            try:
                p = subprocess.run([context['ssh'], '-i', str(key), '-o', 'IdentitiesOnly=yes',
                                    '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=12',
                                    '-o', 'StrictHostKeyChecking=accept-new', 'root@' + host, 'python3 -B -'],
                                   input=code, stdout=subprocess.PIPE, stderr=log, timeout=650, env=env)
                log.write(p.stdout)
                result = json.loads(p.stdout)
                result.update(host=host, ssh_exit_code=p.returncode)
                if p.returncode:
                    result['status'] = 'failed'
                return result
            except Exception as exc:
                return dict(host=host, status='failed', error_type=type(exc).__name__, log=str(log_path))

    # 独立 checkout 可并发；不启动旧 ArcVexa runner，不执行设备工作负载。
    with concurrent.futures.ThreadPoolExecutor(max_workers=9) as pool:
        futures = [pool.submit(remote, host) for host in HOSTS]
        windows_future = pool.submit(prepare, 'D:/cross_zone/exp', base / 'exp-clone-windows.log')
        windows = windows_future.result()
        hosts = [f.result() for f in futures]
    passed = windows['status'] == 'passed' and all(h['status'] == 'passed' for h in hosts)
    report = dict(phase='exp_pr1_clone', status='passed' if passed else 'failed',
                  windows=windows, hosts=hosts, npu_tests_run=False, arcvexa_tests_restarted=False)
    (base / 'exp-clone-results.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    if passed:
        print(json.dumps(report))
    else:
        compact = dict(phase=report['phase'], status='failed',
                       windows={k: windows[k] for k in ('status', 'stage', 'reason', 'error_type') if k in windows},
                       failed_hosts=[{k: h[k] for k in ('host', 'stage', 'reason', 'error_type') if k in h}
                                     for h in hosts if h['status'] != 'passed'],
                       saved_report='exp-clone-results.json', npu_tests_run=False)
        print(json.dumps(compact), file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
