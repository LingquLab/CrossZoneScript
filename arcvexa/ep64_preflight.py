"""只读检查用户指定八机的 EP64 环境，默认仅检查 NPU 0..7，不运行测试。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess


HOSTS = ['141.61.54.180','141.61.54.176','141.61.54.172','141.61.54.168',
         '141.61.54.220','141.61.54.216','141.61.54.212','141.61.54.208']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数 JSON；默认无参数，仅接受空对象')
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    base, scripts = Path.cwd(), Path(__file__).resolve().parent
    context = json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    key = next((p for p in (Path(context['private_key_path']).parent/'npass_id_rsa',
                           base/'npass_id_rsa', Path.home()/'.ssh/npass_id_rsa',
                           Path.home()/'npass_id_rsa') if p.is_file()), None)
    assert key is not None
    env = dict(os.environ)
    env['PATH'] = str(Path(context['ssh']).parent) + os.pathsep + env.get('PATH', '')
    code = 'HOSTS = ' + repr(HOSTS) + '\nSTATUS_SOURCE = ' + repr(
        (scripts/'diagnostics/check_npu_status.py').read_text(encoding='utf-8')) + '\n'
    code += (scripts/'ep64_preflight_remote.py').read_text(encoding='utf-8')
    def inspect(host):
        with (base/('ep64-preflight-'+host+'.log')).open('wb') as log:
            try:
                p = subprocess.run([context['ssh'],'-i',str(key),'-o','IdentitiesOnly=yes',
                    '-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=accept-new',
                    'root@'+host,'python3 -B -'], input=code.encode(), stdout=subprocess.PIPE,
                    stderr=log, timeout=240, env=env)
                log.write(p.stdout)
                return dict(host=host, ssh_exit_code=p.returncode,
                            **(json.loads(p.stdout) if p.returncode == 0 else dict(inspection_complete=False)))
            except subprocess.TimeoutExpired:
                return dict(host=host, inspection_complete=False, error='ssh_timeout')
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        hosts = list(pool.map(inspect, HOSTS))
    assert len(hosts) == 8 and all(h['inspection_complete'] for h in hosts), 'preflight_incomplete_read_saved_logs'
    report = dict(inspection_complete=True, scope='ep64_environment_and_occupancy', hosts=hosts,
                  all_64_devices_idle=all(h['safe_to_use'] for h in hosts), npu_tests_run=False)
    (base/'ep64-preflight-results.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    for host in hosts:
        host['npu_info'] = host['npu_info'][:2000]
    print(json.dumps(report))


if __name__ == '__main__':
    main()
