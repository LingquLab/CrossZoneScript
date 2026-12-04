"""部署固定源码并准备 arc-vexa Python 3.12；不修改系统 Python/CANN，不运行 NPU。"""
import concurrent.futures
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import ssl
import subprocess
import sys
import tarfile
import urllib.request


def main():
    root = Path('/home/c00996840/ai/ArcVexa')
    package = root/'.arcvexa/packages/ep64-source.tar'
    logs = root/'run/scripts'
    logs.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    log_path = logs/('ep64-deploy_'+stamp+'.log')
    receipt = logs/'ep64-deploy-result.json'
    result = dict(status='failed', candidate=PAYLOAD['candidate'], npu_tests_run=False)
    stage = 'verify_source_package'
    env = dict(os.environ, TMPDIR=str(root/'.arcvexa/tmp'))
    Path(env['TMPDIR']).mkdir(exist_ok=True)
    def proxy_probe(url):
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler(dict(http=PAYLOAD['proxy'], https=PAYLOAD['proxy'])),
                urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
            request = urllib.request.Request(url, method='HEAD')
            with opener.open(request, timeout=15) as response:
                return dict(url=url, reachable=response.status==200, http_status=response.status)
        except Exception as error:
            return dict(url=url, reachable=False, error_type=type(error).__name__)
    with log_path.open('xb') as log:
        def run(argv, timeout=120, capture=False):
            p = subprocess.Popen(list(map(str,argv)), cwd=root, env=env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE if capture else log, stderr=log, start_new_session=True)
            try:
                output, _ = p.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGTERM)
                try: p.communicate(timeout=20)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.communicate(timeout=10)
                raise
            assert p.returncode == 0, 'command_exit_'+str(p.returncode)
            return output.decode().strip() if capture else None
        try:
            assert os.geteuid()==0 and not root.is_symlink() and not receipt.exists()
            with package.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            assert digest == PAYLOAD['sha256']
            assert not (root/'REVISION').exists(), 'existing_deployment_requires_inspection'
            with tarfile.open(package) as archive:
                for member in archive:
                    path = Path(member.name)
                    assert not path.is_absolute() and '..' not in path.parts and (member.isfile() or member.isdir())
                    assert path.parts[0] not in ('.git','backup','run')
                archive.extractall(root, filter='data')
            (root/'REVISION').write_text(PAYLOAD['candidate']+'\n')
            stage = 'initialize_pinned_backend_sources'
            revisions = []
            for item in PAYLOAD['repositories']:
                target = root/item['path']
                run(['git','clone','--no-checkout',root/'.arcvexa/ep64-bundles'/item['bundle'],target])
                run(['git','-C',target,'checkout','--detach',item['commit']])
                actual = run(['git','-C',target,'rev-parse','HEAD'], capture=True)
                assert actual == item['commit']
                run(['git','-C',target,'remote','set-url','origin',item['url']])
                revisions.append(dict(path=item['path'], commit=actual))
            result['sources'] = revisions
            stage = 'proxy_reachability'
            urls = ['https://pypi.org/simple/numpy/', 'https://download.pytorch.org/whl/cpu/torch/',
                    'https://conda.anaconda.org/conda-forge/linux-aarch64/repodata.json.zst']
            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                result['proxy_checks'] = list(pool.map(proxy_probe, urls))
            result['proxy_tls_bypass'] = 'request_local'
            stage = 'discover_existing_conda'
            conda = Path('/home/anaconda3/bin/conda')
            assert conda.is_file()
            result['registered_environments'] = json.loads(run([conda,'env','list','--json'],capture=True))['envs']
            stage = 'bootstrap_arc_vexa'
            assert all(p['reachable'] for p in result['proxy_checks']), 'required_proxy_endpoint_unreachable'
            run(['bash',root/'tools/environment/install_miniconda.sh','--install','--bootstrap-only',
                 '--conda',conda,'--python-version','3.12','--pip-proxy',PAYLOAD['proxy'],'--insecure'], timeout=1500)
            state = json.loads((root/'.arcvexa/conda.json').read_text())
            result['environment'] = state
            version = run([Path(state['prefix'])/'bin/python','-c','import json,sys; print(json.dumps(list(sys.version_info[:3])))'], capture=True)
            assert json.loads(version)[:2] == [3,12], 'arc_vexa_requires_selected_python312'
            result.update(status='passed', python_version=json.loads(version), backend_dependencies_installed=False)
        except Exception as error:
            result.update(failed_stage=stage, error_type=type(error).__name__,
                          reason=str(error) if isinstance(error,AssertionError) else 'see_saved_log')
    result['log'] = str(log_path)
    shutil.copyfile(log_path, logs/'ep64-deploy_final.log')
    receipt.write_text(json.dumps(result,indent=2))
    print(json.dumps(result))
    return 0 if result['status']=='passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
