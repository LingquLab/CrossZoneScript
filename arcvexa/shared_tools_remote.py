"""在共享环境补齐 HCCL、ops-transformer 和历史 moe-test 依赖，不运行设备负载。"""
import datetime
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess


COMMIT='7c19daf1cc1719ca898e1dc11a54f6450142b35c'
PROXY='http://141.1.209.5:9999'


def main():
    root=Path('/home/c00996840/ai/ArcVexa')
    assert (root/'REVISION').read_text().strip()==COMMIT
    shared=json.loads((root/'.arcvexa/conda.json').read_text())
    prefix=Path(shared['prefix'])
    assert prefix.name=='arc-vexa'
    python=prefix/'bin/python'
    logs=root/'run/scripts'
    stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    log_path=logs/('green-shared-tools_'+stamp+'.log')
    temporary=root/'.arcvexa/tmp/shared-tools'
    temporary.mkdir(parents=True,exist_ok=True)
    env=dict(os.environ,http_proxy=PROXY,https_proxy=PROXY,HTTP_PROXY=PROXY,HTTPS_PROXY=PROXY,
             PIP_CONFIG_FILE='/dev/null',PIP_INDEX_URL='https://pypi.org/simple',PIP_EXTRA_INDEX_URL='',
             PIP_CACHE_DIR=str(root/'.arcvexa/cache/pip'),TMPDIR=str(temporary),
             LD_LIBRARY_PATH=str(prefix/'lib')+':'+os.getenv('LD_LIBRARY_PATH',''),
             NO_PROXY='localhost,127.0.0.1',no_proxy='localhost,127.0.0.1',GIT_TERMINAL_PROMPT='0')
    env.pop('PIP_TRUSTED_HOST',None)
    args=[str(python),str(root/'arcvexa'),'install','hccl','ops-transformer','moe-test','--pip-proxy',PROXY,'--pip-timeout','120']
    for host in ('pypi.org','files.pythonhosted.org','download.pytorch.org','download-r2.pytorch.org'):
        args+=['--pip-trusted-host',host]
    result=dict(commit=COMMIT,python=str(python),profiles=['common','hccl','ops-transformer','moe-test'],
                installation_passed=False,npu_tests_run=False,logs=str(log_path))
    try:
        with log_path.open('wb') as log:
            process=subprocess.Popen(args,cwd=root,env=env,stdout=log,stderr=log,start_new_session=True)
            (logs/'green-shared-tools-owner.json').write_text(json.dumps(dict(pid=process.pid,commit=COMMIT)),encoding='utf-8')
            try:
                code=process.wait(timeout=3600)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid,signal.SIGTERM)
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid,signal.SIGKILL)
                    process.wait(timeout=10)
                raise
            assert code==0,'support_tools_install_failed'
            probe="import importlib.metadata as m,json; from packaging.specifiers import SpecifierSet; versions={name:m.version(name) for name in ('torch','torch-npu','numpy')}; assert versions['torch'] in SpecifierSet('==2.13.0'); assert versions['torch-npu'] in SpecifierSet('==2.13.0rc1'); assert versions['numpy'] in SpecifierSet('>=1.26,<2'); print(json.dumps(versions))"
            checked=subprocess.run([str(python),'-c',probe],cwd=root,env=env,stdout=subprocess.PIPE,stderr=log,timeout=60)
            assert checked.returncode==0,'shared_dependency_versions_changed'
            result['versions']=json.loads(checked.stdout)
            result.update(status='passed',installation_passed=True)
    except Exception as exc:
        result.update(status='failed',stage='install_support_tools',error_type=type(exc).__name__)
    finally:
        shutil.copyfile(log_path,logs/'green-shared-tools_final.log')
        (logs/'green-shared-tools-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))
    return 0 if result['status']=='passed' else 1


if __name__=='__main__':
    raise SystemExit(main())
