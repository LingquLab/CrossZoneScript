"""仅准备共享 Conda/Python，不安装后端包、不启动 NPU 用例。"""
import datetime
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess


COMMIT='7c19daf1cc1719ca898e1dc11a54f6450142b35c'


def main():
    root=Path('/home/c00996840/ai/ArcVexa')
    assert (root/'REVISION').read_text().strip()==COMMIT
    logs=root/'run/scripts'
    stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    log_path=logs/('green-shared-conda_'+stamp+'.log')
    temporary=root/'.arcvexa/tmp/shared-conda'
    temporary.mkdir(parents=True,exist_ok=True)
    env=dict(os.environ,TMPDIR=str(temporary))
    args=['bash',str(root/'tools/environment/install_miniconda.sh'),'--install','--bootstrap-only',
          '--pip-proxy','http://141.1.209.5:9999','--insecure']
    if Path('/root/miniconda3/bin/conda').is_file():
        args+=['--conda','/root/miniconda3/bin/conda']
    result=dict(commit=COMMIT,backend_dependencies_installed=False,backend_builds_run=False,npu_tests_run=False,
                miniconda_conda_tls_bypass='command_local',logs=str(log_path))
    try:
        with log_path.open('wb') as log:
            process=subprocess.Popen(args,cwd=root,env=env,stdout=log,stderr=log,start_new_session=True)
            (logs/'green-shared-conda-owner.json').write_text(json.dumps(dict(pid=process.pid,commit=COMMIT)),encoding='utf-8')
            try:
                code=process.wait(timeout=1800)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid,signal.SIGTERM)
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid,signal.SIGKILL)
                    process.wait(timeout=10)
                raise
            assert code==0,'conda_bootstrap_failed'
            state=json.loads((root/'.arcvexa/conda.json').read_text())
            prefix=Path(state['prefix'])
            assert state['name']=='arc-vexa' and prefix.name=='arc-vexa'
            assert (prefix/'conda-meta/history').is_file()
            probe=subprocess.run([str(prefix/'bin/python'),'-c',
                                  'import json,sys; assert sys.version_info>=(3,11); print(json.dumps(dict(version=list(sys.version_info[:3]),executable=sys.executable)))'],
                                 cwd=root,env=env,stdout=subprocess.PIPE,stderr=log,timeout=60)
            assert probe.returncode==0,'shared_python_probe_failed'
            result.update(status='passed',conda=state['conda'],prefix=str(prefix),python=json.loads(probe.stdout))
    except Exception as exc:
        result.update(status='failed',stage='bootstrap_shared_conda',error_type=type(exc).__name__)
    finally:
        shutil.copyfile(log_path,logs/'green-shared-conda_final.log')
        (logs/'green-shared-conda-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))
    return 0 if result['status']=='passed' else 1


if __name__=='__main__':
    raise SystemExit(main())
