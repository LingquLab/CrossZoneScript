"""固定镜像与host工具，独立容器构建并验证指定Python API后端；默认TileXR。"""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess

from docker_green import HOSTS, TARGET, Parser


def main(backend='tilexr'):
    assert backend in ('tilexr','deepep-lueelu','deepep-ascend')
    parser = Parser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge参数JSON；仅接受空对象；构建并测试指定API后端')
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    base = Path.cwd()
    context = json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    assert context['hosts'] == HOSTS and context['target'] == TARGET
    env = dict(os.environ)
    env['PATH'] = str(Path(context['ssh']).parent)+os.pathsep+env.get('PATH','')
    code = Path(__file__).with_name('docker_backend_api_probe_remote.py').read_bytes()
    prerequisites = dict(zip(HOSTS,('rdma-mapped18-probe','rdma-enumerate63-probe')))

    def probe(host):
        with (base/('green-docker-api-'+backend+'-'+host+'.log')).open('wb') as log:
            command = [context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes',
                '-o','BatchMode=yes','-o','ConnectTimeout=15','-o','StrictHostKeyChecking=accept-new',
                'root@'+host,'/usr/bin/python3.11 -B - '+backend+' '+prerequisites[host]]
            p = subprocess.run(command,env=env,input=code,stdout=subprocess.PIPE,stderr=log,timeout=5200)
            log.write(p.stdout)
        return dict(host=host,ssh_exit_code=p.returncode,**json.loads(p.stdout))

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(probe,HOSTS))
    passed = all(item['status']=='passed' and item['ssh_exit_code']==0 for item in hosts)
    report = dict(status='passed' if passed else 'failed',phase='backend-api-probe',backend=backend,hosts=hosts)
    (base/('green-docker-api-'+backend+'-results.json')).write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
