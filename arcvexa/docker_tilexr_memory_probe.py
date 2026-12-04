"""优先验证TileXR原生memory双卡闭环：复用镜像、独立容器构建、空闲检查及退出清理。"""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess

from docker_green import HOSTS, TARGET, Parser


def main():
    parser = Parser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge参数JSON；仅接受空对象；构建并执行memory正确性用例')
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    base = Path.cwd()
    context = json.loads((base / 'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    assert context['hosts'] == HOSTS and context['target'] == TARGET
    env = dict(os.environ)
    env['PATH'] = str(Path(context['ssh']).parent) + os.pathsep + env.get('PATH', '')
    code = Path(__file__).with_name('docker_tilexr_memory_probe_remote.py').read_bytes()

    def probe(host):
        with (base / ('green-docker-tilexr-memory-' + host + '.log')).open('wb') as log:
            p = subprocess.run([context['ssh'], '-i', context['private_key_path'], '-o', 'IdentitiesOnly=yes',
                '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15', '-o', 'StrictHostKeyChecking=accept-new',
                'root@' + host, '/usr/bin/python3.11 -B -'], env=env, input=code,
                stdout=subprocess.PIPE, stderr=log, timeout=3300)
            log.write(p.stdout)
        return dict(host=host, ssh_exit_code=p.returncode, **json.loads(p.stdout))

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(probe, HOSTS))
    passed = all(item['status'] == 'passed' and item['ssh_exit_code'] == 0 for item in hosts)
    report = dict(status='passed' if passed else 'failed', phase='tilexr-memory-probe', hosts=hosts)
    (base / 'green-docker-tilexr-memory-results.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True))
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
