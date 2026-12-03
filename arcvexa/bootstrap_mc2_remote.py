"""在隔离环境安装 MC2 依赖，并在确认空闲的卡上运行最小闭环。"""
import argparse
import datetime
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import sysconfig
import time


COMMIT='fb81ed926c929cc4ab269bee4c4e3692adc800fc'
PROXY='http://141.1.209.5:9999'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--resume-install-pid',type=int,help='等待已确认的本轮 pip 进程结束并核验依赖；默认重新执行安装')
    options=parser.parse_args()
    root=Path('/home/c00996840/ai/ArcVexa')
    assert os.geteuid()==0 and (root/'REVISION').read_text().strip()==COMMIT
    control=sys.executable
    logs=root/'run/scripts'
    stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    runtime=root/'.arcvexa'
    runtime.mkdir(exist_ok=True)
    site=runtime/'site.json'
    settings=json.loads(site.read_text()) if site.is_file() else {}
    for name in ('common','mc2','tilexr','deepep-lueelu','deepep-ascend','ops-transformer','moe-test'):
        variable='ARCVEXA_'+name.upper().replace('-','_')
        settings.setdefault(variable+'_BASE_PYTHON','/usr/bin/python3.11')
        settings.setdefault(variable+'_CANN_HOME','/usr/local/Ascend/cann-9.1.0' if name=='ops-transformer' else '/usr/local/Ascend/cann-9.2.0')
    site.write_text(json.dumps(settings,indent=2)+'\n',encoding='utf-8')
    temporary=runtime/'tmp/mc2-bootstrap'
    temporary.mkdir(parents=True,exist_ok=True)
    env=dict(os.environ,http_proxy=PROXY,https_proxy=PROXY,HTTP_PROXY=PROXY,HTTPS_PROXY=PROXY,
             NO_PROXY='localhost,127.0.0.1',no_proxy='localhost,127.0.0.1',PIP_CONFIG_FILE='/dev/null',
             PIP_INDEX_URL='https://pypi.org/simple',PIP_EXTRA_INDEX_URL='',PIP_CACHE_DIR=str(runtime/'cache/pip'),
             TMPDIR=str(temporary),ASCEND_PROCESS_LOG_PATH=str(root/'run/plog/green-mc2'),GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='never')
    env.pop('PIP_TRUSTED_HOST',None)
    result=dict(commit=COMMIT,backend='mc2',installation_passed=False,api_import_passed=False,
                npu_smoke_passed=False,cleanup='not_started',devices=[],logs=str(logs))
    result['installation_resumed']=options.resume_install_pid is not None
    log_path=logs/('green-mc2-bootstrap_'+stamp+'.log')
    stage='install'
    try:
        with log_path.open('wb') as log:
            def run(args,capture=False,timeout=120,data=None,allowed=(0,)):
                p=subprocess.run(list(map(str,args)),cwd=root,env=env,input=data,
                                 stdout=subprocess.PIPE if capture else log,stderr=log,timeout=timeout)
                if p.returncode not in allowed:
                    raise subprocess.CalledProcessError(p.returncode,'mc2-bootstrap-'+stage)
                return p.returncode,p.stdout.decode('utf-8').strip() if capture else ''
            python=runtime/'envs/mc2/bin/python'
            if options.resume_install_pid is not None:
                stage='wait_existing_install'
                assert options.resume_install_pid>1
                prior=Path('/proc')/str(options.resume_install_pid)
                deadline=time.monotonic()+1200
                while prior.exists():
                    try:
                        args=prior.joinpath('cmdline').read_bytes().decode().split('\0')
                        status=prior.joinpath('status').read_text()
                    except FileNotFoundError:
                        break
                    if '\nState:\tZ' in status:
                        break
                    assert str(python) in args and 'pip' in args and 'install' in args,'prior_pid_identity_changed'
                    if time.monotonic()>=deadline:
                        raise TimeoutError('existing_pip_still_running_no_duplicate_install_started')
                    time.sleep(5)
                result['prior_installer_pid']=options.resume_install_pid
            else:
                args=[control,root/'arcvexa','install','mc2','--pip-proxy',PROXY,'--pip-timeout','120']
                for host in ('pypi.org','files.pythonhosted.org','download.pytorch.org','download-r2.pytorch.org'):
                    args+=['--pip-trusted-host',host]
                installer=subprocess.Popen(list(map(str,args)),cwd=root,env=env,stdout=log,stderr=log,start_new_session=True)
                try:
                    code=installer.wait(timeout=1200)
                except subprocess.TimeoutExpired:
                    os.killpg(installer.pid,signal.SIGTERM)
                    try:
                        installer.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        os.killpg(installer.pid,signal.SIGKILL)
                        installer.wait(timeout=10)
                    raise
                if code:
                    raise subprocess.CalledProcessError(code,'mc2-bootstrap-install')
            stage='verify_dependencies'
            run([python,'-m','pip','check'],timeout=60)
            result['installation_passed']=True
            stage='import_api'
            activate=['bash','-c','source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null && exec "$@"','arcvexa-check']
            probe="import json,torch,torch_npu,numpy; assert callable(torch_npu.npu_moe_distribute_dispatch_v2); assert callable(torch_npu.npu_moe_distribute_combine_v2); print(json.dumps(dict(torch=torch.__version__,torch_npu=torch_npu.__version__,numpy=numpy.__version__)))"
            _,versions=run(activate+[python,'-c',probe],capture=True,timeout=60)
            result['versions']=json.loads(versions.splitlines()[-1])
            result['api_import_passed']=True
            stage='compiler_capabilities'
            candidates=[shutil.which('g++'),shutil.which('clang++'),'/usr/bin/g++-13','/usr/bin/g++-14',
                        '/usr/local/gcc-13/bin/g++','/usr/local/gcc-14/bin/g++']
            compilers=[]
            for compiler in dict.fromkeys(value for value in candidates if value):
                if not Path(compiler).is_file():
                    continue
                output=temporary/('format-probe-'+str(len(compilers)))
                code,_=run([compiler,'-std=c++20','-x','c++','-','-o',output],timeout=30,
                           data=b'#include <format>\nint main(){return std::format("{}",1).empty();}\n',allowed=(0,1))
                compilers.append(dict(path=compiler,std_format_link_passed=code==0))
                if output.exists():
                    output.unlink()
            result['cxx20_compilers']=compilers
            _,header=run(['/usr/bin/python3.11','-c','import json,sysconfig,pathlib; p=pathlib.Path(sysconfig.get_path("include"))/"Python.h"; print(json.dumps(dict(path=str(p),exists=p.is_file())))'],capture=True)
            result['python311_headers']=json.loads(header)
            stage='occupancy_before'
            checker=logs/'green-inventory-tools/check_npu_status.py'
            inventory=logs/'green-mc2-env-list.json'
            config=dict(version=1,defaults=dict(devices=list(range(8)),probe_timeout_seconds=15),environments=[dict(name='green-local',ssh='local')])
            inventory.write_text(json.dumps(config),encoding='utf-8')
            _,state=run([control,checker,inventory],capture=True,timeout=45,allowed=(0,1,3))
            observed=json.loads(state)['environments'][0]['devices']
            idle={item['id'] for item in observed if item['state']=='idle'}
            first=next((device for device in range(7) if device in idle and device+1 in idle),None)
            assert first is not None,'no_confirmed_idle_device_pair'
            devices=[first,first+1]
            result['devices']=devices
            config['defaults']['devices']=devices
            inventory.write_text(json.dumps(config),encoding='utf-8')
            _,state=run([control,checker,inventory],capture=True,timeout=45)
            assert json.loads(state)['safe_to_use']
            stage='npu_smoke'
            case=dict(name='green-mc2-balanced-ep2',workload='mc2',operation='dispatch-combine',timeout=300,
                      input=dict(source='synthetic',tokens_per_rank=32,hidden_size=4096,num_experts=4,topk=1,
                                 dtype='bfloat16',seed=20261203,weights='uniform',routing=dict(pattern='balanced',distinct_ranks=True)),
                      execution=dict(nproc_per_node=2,first_npu=first,master_port=29651,warmup=1,iterations=3,alignment='none'))
            case_path=logs/('green-mc2-smoke-'+stamp+'.json')
            case_path.write_text(json.dumps(dict(cases=[case]),indent=2),encoding='utf-8')
            destination=root/'run'/('green-mc2-smoke-'+stamp)
            process=subprocess.Popen([control,str(root/'arcvexa'),'batch',str(case_path),'--output',str(destination)],
                                     cwd=root,env=env,stdout=log,stderr=log,stdin=subprocess.DEVNULL,start_new_session=True)
            (logs/'green-mc2-owner.json').write_text(json.dumps(dict(pid=process.pid,devices=devices,case=str(case_path))),encoding='utf-8')
            try:
                code=process.wait(timeout=350)
            except subprocess.TimeoutExpired:
                result['cleanup']='unconfirmed'
                os.killpg(process.pid,signal.SIGTERM)
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid,signal.SIGKILL)
                    process.wait(timeout=10)
                raise RuntimeError('owned_operator_timeout_cleanup_unconfirmed')
            summaries=list(destination.glob('*/summary.json'))
            assert len(summaries)==1,'operator_summary_missing'
            records=json.loads(summaries[0].read_text())
            nodes=records[0]['nodes']
            ranks=nodes[0].get('operator_results',[])
            result['summary']=str(summaries[0])
            result['rank_statuses']=[dict(rank=item['rank'],status=item['status'],cleanup=item['cleanup']) for item in ranks]
            result['cleanup']='completed' if len(ranks)==2 and all(item['cleanup']=='completed' for item in ranks) else 'unconfirmed'
            result['npu_smoke_passed']=code==0 and records[0]['status']=='passed' and len(ranks)==2 and all(item['status']=='passed' for item in ranks)
            stage='occupancy_after'
            _,state=run([control,checker,inventory],capture=True,timeout=45,allowed=(0,1,3))
            result['post_test_occupancy']=json.loads(state)['environments'][0]['devices']
            assert result['npu_smoke_passed'] and result['cleanup']=='completed'
            assert all(item['state']=='idle' for item in result['post_test_occupancy'])
            result['status']='passed'
    except Exception as exc:
        result.update(status='failed',failed_stage=stage,error_type=type(exc).__name__,exit_code=getattr(exc,'returncode',None))
    finally:
        shutil.copyfile(log_path,logs/'green-mc2-bootstrap_final.log')
        (logs/'green-mc2-bootstrap-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))
    return 0 if result.get('status')=='passed' else 1


if __name__=='__main__':
    raise SystemExit(main())
