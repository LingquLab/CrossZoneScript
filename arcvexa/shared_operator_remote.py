"""在统一 Conda 环境构建所选后端，并在空闲卡上运行统一输入的最小闭环。"""
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys


COMMIT='d33dba9f6536ad3e3fe328117e75f0dd01d67d3d'
PROXY='http://141.1.209.5:9999'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend',choices=('mc2','tilexr','deepep-lueelu','deepep-ascend'),default='mc2')
    parser.add_argument('--install-timeout',type=int,default=3600,help='安装阶段总时限秒数，默认 3600')
    options=parser.parse_args()
    backend=options.backend
    assert options.install_timeout>0,'install_timeout_must_be_positive'
    prefix_name='green-shared-'+backend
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
        settings.setdefault(variable+'_CANN_HOME','/usr/local/Ascend/cann-9.1.0' if name=='ops-transformer' else '/usr/local/Ascend/cann-9.2.0')
    site.write_text(json.dumps(settings,indent=2)+'\n',encoding='utf-8')
    temporary=runtime/('tmp/shared-'+backend)
    temporary.mkdir(parents=True,exist_ok=True)
    env=dict(os.environ,http_proxy=PROXY,https_proxy=PROXY,HTTP_PROXY=PROXY,HTTPS_PROXY=PROXY,
             NO_PROXY='localhost,127.0.0.1',no_proxy='localhost,127.0.0.1',PIP_CONFIG_FILE='/dev/null',
             PIP_INDEX_URL='https://pypi.org/simple',PIP_EXTRA_INDEX_URL='',PIP_CACHE_DIR=str(runtime/'cache/pip'),
             TMPDIR=str(temporary),ASCEND_PROCESS_LOG_PATH=str(root/'run/plog'/prefix_name),GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='never')
    env.pop('PIP_TRUSTED_HOST',None)
    result=dict(commit=COMMIT,backend=backend,installation_passed=False,api_import_passed=False,
                npu_smoke_passed=False,cleanup='not_started',devices=[],logs=str(logs))
    result['shared_conda']=True
    log_path=logs/(prefix_name+'-bootstrap_'+stamp+'.log')
    stage='install'
    try:
        with log_path.open('wb') as log:
            def run(args,capture=False,timeout=120,data=None,allowed=(0,)):
                p=subprocess.run(list(map(str,args)),cwd=root,env=env,input=data,
                                 stdout=subprocess.PIPE if capture else log,stderr=log,timeout=timeout)
                if p.returncode not in allowed:
                    raise subprocess.CalledProcessError(p.returncode,backend+'-bootstrap-'+stage)
                return p.returncode,p.stdout.decode('utf-8').strip() if capture else ''
            shared=json.loads((runtime/'conda.json').read_text())
            prefix=Path(shared['prefix'])
            assert shared['name']=='arc-vexa' and prefix.name=='arc-vexa'
            python=prefix/'bin/python'
            env['LD_LIBRARY_PATH']=str(prefix/'lib')+':'+env.get('LD_LIBRARY_PATH','')
            result['python']=str(python)
            profiles=['mc2','simai'] if backend=='mc2' else [backend]
            args=[control,root/'arcvexa','install',*profiles,'--operator-api','--pip-proxy',PROXY,'--pip-timeout','120','--conda-insecure']
            for host in ('pypi.org','files.pythonhosted.org','download.pytorch.org','download-r2.pytorch.org'):
                args+=['--pip-trusted-host',host]
            installer=subprocess.Popen(list(map(str,args)),cwd=root,env=env,stdout=log,stderr=log,start_new_session=True)
            (logs/(prefix_name+'-install-owner.json')).write_text(json.dumps(dict(pid=installer.pid,commit=COMMIT,profiles=['common',*profiles])),encoding='utf-8')
            try:
                code=installer.wait(timeout=options.install_timeout)
            except subprocess.TimeoutExpired:
                os.killpg(installer.pid,signal.SIGTERM)
                try:
                    installer.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    os.killpg(installer.pid,signal.SIGKILL)
                    installer.wait(timeout=10)
                raise
            if code:
                raise subprocess.CalledProcessError(code,'shared-'+backend+'-install')
            stage='verify_dependencies'
            run([python,'-I','-m','pip','check'],timeout=60)
            result['installation_passed']=True
            stage='import_api'
            activate=['bash','-c','source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null && exec "$@"','arcvexa-check']
            imports={
                'mc2':'assert callable(torch_npu.npu_moe_distribute_dispatch_v2); assert callable(torch_npu.npu_moe_distribute_combine_v2)',
                'tilexr':'from tilexr_moonep import TileXRMoonEPBuffer; assert callable(TileXRMoonEPBuffer.dispatch); assert callable(TileXRMoonEPBuffer.combine)',
                'deepep-lueelu':'from deep_ep import ElasticBuffer; assert callable(ElasticBuffer.dispatch); assert callable(ElasticBuffer.combine)',
                'deepep-ascend':'from deep_ep import EPBuffer; assert callable(EPBuffer.dispatch); assert callable(EPBuffer.combine)',
            }
            if backend=='tilexr':
                env['PYTHONPATH']=str(root/'third_party/TileXR/integrations/moonep_torch')
                env['TILEXR_INSTALL_PREFIX']=str(root/'.arcvexa/install/tilexr-api')
                env['LD_LIBRARY_PATH']=str(root/'.arcvexa/install/tilexr-api/lib')+':'+str(root/'.arcvexa/install/tilexr-api/lib64')+':'+env.get('LD_LIBRARY_PATH','')
            elif backend=='deepep-ascend':
                env['PYTHONPATH']=str(prefix/'lib/arcvexa/backends/deepep-ascend')
                env['LD_LIBRARY_PATH']=str(prefix/'lib')+':'+env.get('LD_LIBRARY_PATH','')
            probe='import json,torch,torch_npu,numpy; '+imports[backend]+'; print(json.dumps(dict(torch=torch.__version__,torch_npu=torch_npu.__version__,numpy=numpy.__version__)))'
            _,versions=run(activate+[python,'-c',probe],capture=True,timeout=60)
            result['versions']=json.loads(versions.splitlines()[-1])
            result['api_import_passed']=True
            stage='occupancy_before'
            checker=logs/'green-inventory-tools/check_npu_status.py'
            inventory=logs/(prefix_name+'-env-list.json')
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
            result['cleanup']='unconfirmed'
            case_timeout=900 if backend=='deepep-ascend' else 600
            case=dict(name=prefix_name+'-balanced-ep2',workload=backend,operation='dispatch-combine',timeout=case_timeout,
                      input=dict(source='synthetic',tokens_per_rank=32,hidden_size=4096,num_experts=4,topk=1,
                                 dtype='bfloat16',seed=20261203,weights='uniform',routing=dict(pattern='balanced',distinct_ranks=True)),
                      execution=dict(nproc_per_node=2,first_npu=first,master_port={'mc2':29651,'tilexr':29661,'deepep-lueelu':29671,'deepep-ascend':29681}[backend],warmup=1,iterations=3,alignment='none'))
            case_path=logs/(prefix_name+'-smoke-'+stamp+'.json')
            case_path.write_text(json.dumps(dict(cases=[case]),indent=2),encoding='utf-8')
            destination=root/'run'/(prefix_name+'-smoke-'+stamp)
            process=subprocess.Popen([control,str(root/'arcvexa'),'batch',str(case_path),'--output',str(destination)],
                                     cwd=root,env=env,stdout=log,stderr=log,stdin=subprocess.DEVNULL,start_new_session=True)
            (logs/(prefix_name+'-owner.json')).write_text(json.dumps(dict(pid=process.pid,devices=devices,case=str(case_path))),encoding='utf-8')
            try:
                code=process.wait(timeout=case_timeout+60)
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
            result['post_test_occupancy']=[dict(id=item['id'],state=item['state'])
                                           for item in json.loads(state)['environments'][0]['devices']]
            assert result['npu_smoke_passed'] and result['cleanup']=='completed'
            assert all(item['state']=='idle' for item in result['post_test_occupancy'])
            result['status']='passed'
    except Exception as exc:
        result.update(status='failed',failed_stage=stage,error_type=type(exc).__name__,exit_code=getattr(exc,'returncode',None))
        if isinstance(exc,(AssertionError,RuntimeError)):
            result['reason']=str(exc)
        if log_path.is_file():
            errors=[line for line in log_path.read_text(errors='replace').splitlines()
                    if re.search(r'^ERROR:|ImportError:|ModuleNotFoundError:|RuntimeError:|ValueError:|cannot open shared object|undefined symbol',line)]
            result['diagnostics']=[re.sub(r'https?://\S+','<download-url>',line)[:250] for line in errors[-3:]
                                   if not re.search(r'password|token|secret|Authorization|PRIVATE KEY',line,re.I)]
    finally:
        if result['devices'] and 'post_test_occupancy' not in result:
            try:
                with log_path.open('ab') as log:
                    checked=subprocess.run([control,str(logs/'green-inventory-tools/check_npu_status.py'),
                                            str(logs/(prefix_name+'-env-list.json'))],
                                           cwd=root,env=env,stdout=subprocess.PIPE,stderr=log,timeout=45)
                result['post_test_occupancy']=[dict(id=item['id'],state=item['state'])
                                               for item in json.loads(checked.stdout)['environments'][0]['devices']]
            except Exception as exc:
                result['post_test_check_error']=type(exc).__name__
        shutil.copyfile(log_path,logs/(prefix_name+'-bootstrap_final.log'))
        (logs/(prefix_name+'-bootstrap-result.json')).write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))
    return 0 if result.get('status')=='passed' else 1


if __name__=='__main__':
    raise SystemExit(main())
