"""将固定 ArcVexa/DeepEP 源码部署到已授权八机，仅准备 Python，不运行设备用例。"""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

from ep64_preflight import HOSTS


CANDIDATE = '323e1f5942b7cfb3eb856fc8c3a21f3881f2c151'
ROOT = '/home/c00996840/ai/ArcVexa'
PROXY = 'http://141.1.209.5:9999'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数 JSON；默认无参数，仅接受空对象')
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    base, scripts = Path.cwd(), Path(__file__).resolve().parent
    prior = json.loads((base/'ep64-preflight-results.json').read_text())
    assert prior['all_64_devices_idle'] and [h['host'] for h in prior['hosts']] == HOSTS
    assert all(not h['deployment_exists'] for h in prior['hosts'])
    context = json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    source = Path(context['source'])
    assert source == Path('D:/cross_zone/ArcVexa')
    key = next((p for p in (Path(context['private_key_path']).parent/'npass_id_rsa',
                           base/'npass_id_rsa', Path.home()/'.ssh/npass_id_rsa',
                           Path.home()/'npass_id_rsa') if p.is_file()), None)
    assert key is not None
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never', GIT_LFS_SKIP_SMUDGE='1')
    env['PATH'] = str(Path(context['ssh']).parent)+os.pathsep+env.get('PATH','')
    cache = source/'run/scripts/cache/ep64'/CANDIDATE
    cache.mkdir(parents=True, exist_ok=True)
    package = cache/'ep64-source.tar'
    repositories = []
    with (base/'ep64-source-package.log').open('wb') as log:
        def run(argv, cwd=source, capture=False, timeout=180):
            p = subprocess.run(list(map(str,argv)),cwd=cwd,env=env,stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE if capture else log,stderr=log,timeout=timeout)
            assert p.returncode == 0, 'source_package_command_failed'
            return p.stdout.decode().strip() if capture else None
        assert not run(['git','status','--porcelain'],capture=True)
        run(['git','fetch','origin','codex/arcvexa-platform'])
        run(['git','merge','--ff-only',CANDIDATE])
        assert run(['git','rev-parse','HEAD'],capture=True)==CANDIDATE
        for relative, parent, url in (
            ('third_party/DeepEP-Ascend','', 'https://github.com/deepseek-ai/DeepEP-Ascend.git'),
            ('third_party/DeepEP-Ascend/third-party/deep_jit','third_party/DeepEP-Ascend',
             'https://github.com/deepseek-ai/DeepJIT.git')):
            path = source/relative
            owner = source/parent
            entry = relative if not parent else 'third-party/deep_jit'
            commit = run(['git','rev-parse','HEAD:'+entry],cwd=owner,capture=True)
            assert run(['git','rev-parse','HEAD'],cwd=path,capture=True)==commit
            assert not run(['git','status','--porcelain'],cwd=path,capture=True)
            bundle = 'backend-'+str(len(repositories))+'.bundle'
            run(['git','bundle','create',cache/bundle,'HEAD'],cwd=path)
            repositories.append(dict(path=relative,commit=commit,bundle=bundle,url=url))
        run(['git','archive','--format=tar','--output',package,CANDIDATE])
        with tarfile.open(package,'a') as archive:
            for item in repositories:
                archive.add(cache/item['bundle'],arcname='.arcvexa/ep64-bundles/'+item['bundle'],recursive=False)
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    payload = dict(candidate=CANDIDATE,sha256=digest,repositories=repositories,proxy=PROXY)
    code = ('PAYLOAD = '+repr(payload)+'\n'+(scripts/'ep64_deploy_remote.py').read_text(encoding='utf-8')).encode()
    options = ['-i',str(key),'-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=15',
               '-o','StrictHostKeyChecking=accept-new']
    scp = str(Path(context['ssh']).with_name('scp.exe' if os.name=='nt' else 'scp'))
    def deploy(host):
        ssh = [context['ssh'],*options,'root@'+host]
        with (base/('ep64-deploy-'+host+'.log')).open('wb') as log:
            try:
                subprocess.run(ssh+['test ! -e '+ROOT+' && mkdir -p '+ROOT+'/.arcvexa/packages'],
                               env=env,stdout=log,stderr=log,timeout=30,check=True)
                subprocess.run([scp,*options,str(package),'root@'+host+':'+ROOT+'/.arcvexa/packages/ep64-source.tar'],
                               env=env,stdout=log,stderr=log,timeout=300,check=True)
                p = subprocess.run(ssh+['python3 -B -'],input=code,env=env,stdout=subprocess.PIPE,stderr=log,timeout=1680)
                log.write(p.stdout)
                result = json.loads(p.stdout) if p.stdout else dict(status='failed',failed_stage='remote_stdout_missing')
                return dict(host=host,ssh_exit_code=p.returncode,**result)
            except (subprocess.TimeoutExpired,subprocess.CalledProcessError) as error:
                return dict(host=host,status='failed',failed_stage='deploy_transport',error_type=type(error).__name__)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        hosts = list(pool.map(deploy,HOSTS))
    report = dict(candidate=CANDIDATE,phase='ep64_source_and_python',hosts=hosts,npu_tests_run=False)
    (base/'ep64-deploy-results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    passed = all(h['status']=='passed' and h.get('ssh_exit_code')==0 for h in hosts)
    if not passed:
        compact = [{k:h[k] for k in ('host','status','failed_stage','reason') if k in h} for h in hosts]
        print(json.dumps(dict(phase=report['phase'],hosts=compact)),file=sys.stderr)
    else:
        print(json.dumps(report))
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
