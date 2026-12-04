"""复用已通过MC2的映射，在新容器构建单个后端并验证API闭环；退出停止本容器。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys

ROOT = Path('/home/c00996840/ai/ArcVexa')
RUNTIME = '8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa'
TOOLING = '379942e479be956b79e2e309ab0db573f60315bf'


def main():
    backend, prerequisite = sys.argv[1:]
    assert backend in ('tilexr','deepep-lueelu','deepep-ascend')
    assert prerequisite in ('rdma-mapped18-probe','rdma-enumerate63-probe')
    state = ROOT/'.arcvexa/docker-validation'/RUNTIME
    receipt = state/('api-'+backend+'.json')
    name = 'arc-vexa-docker-'+RUNTIME[:12]+'-api-'+backend
    data = ROOT/'run/docker'/(RUNTIME[:12]+'-api-'+backend)
    tooling = ROOT/'.arcvexa/docker-tooling'/TOOLING
    launcher = tooling/'tools/docker/container.sh'
    result = dict(status='failed',phase='backend-api-probe',backend=backend,runtime_candidate=RUNTIME,
                  host_tooling_commit=TOOLING,container=name,image_rebuilt=False,npu_tests_run=False)
    stage = 'validate_scope'
    claimed = False
    owned = False
    log = None

    def run(argv,timeout=60,capture=False,allowed=(0,)):
        p = subprocess.Popen(list(map(str,argv)),cwd=ROOT,stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE if capture else log,stderr=log,start_new_session=True)
        try:
            out,_ = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid,signal.SIGTERM)
            try: p.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid,signal.SIGKILL)
                p.communicate(timeout=15)
            raise
        if p.returncode not in allowed:
            raise subprocess.CalledProcessError(p.returncode,'scoped-backend-api-command')
        return p.returncode,out.decode().strip() if capture else ''

    def occupancy(wait=0):
        inventory = dict(version=1,defaults=dict(devices=[0,1],probe_timeout_seconds=15),
                         environments=[dict(name='backend-api-local',ssh='local')])
        checker = ROOT/'.arcvexa/packages/docker'/RUNTIME[:12]/'unpacked/check_npu_status.py'
        p = subprocess.run([sys.executable,str(checker),'-','--wait-timeout',str(wait),'--interval','5'],
            input=json.dumps(inventory).encode(),stdout=subprocess.PIPE,stderr=log,timeout=wait+60)
        assert p.returncode in (0,1,3)
        observed = json.loads(p.stdout)
        compact = [dict(id=item['id'],state=item['state']) for item in observed['environments'][0]['devices']]
        return p.returncode==0 and observed['safe_to_use'],compact

    try:
        assert os.geteuid()==0 and state.is_dir() and not state.is_symlink()
        assert not receipt.exists() and not data.exists(),'backend_already_attempted_requires_inspection'
        previous = json.loads((state/(prerequisite+'.json')).read_text())
        assert previous['npu_smoke_passed'] and previous['owned_container_stopped']
        assert all(item['status']=='passed' and item['cleanup']=='completed' for item in previous['rank_statuses'])
        memory = json.loads((state/'tilexr-memory-probe.json').read_text())
        assert memory['memory_correctness_passed'] and memory['owned_container_stopped']
        assert previous['host_tooling_commit']==TOOLING
        for path,digest in previous['host_tooling_sha256'].items():
            assert path in ('tools/docker/container.sh','tools/common/tool_logging.sh')
            assert hashlib.sha256((tooling/path).read_bytes()).hexdigest()==digest
        stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        log_path = ROOT/'run/scripts'/('green-docker-api-'+backend+'_'+stamp+'.log')
        log = log_path.open('xb')
        result['logs'] = str(log_path)
        _,text = run(['docker','container','inspect',previous['container']],capture=True)
        original = json.loads(text)[0]
        assert original['State']['Status']=='exited' and original['Image']==previous['image_id']
        rdma_ids = sorted(int(item['PathOnHost'].removeprefix('/dev/infiniband/uverbs')) for item in original['HostConfig']['Devices']
                          if re.fullmatch(r'/dev/infiniband/uverbs[0-9]+',item['PathOnHost']))
        assert rdma_ids==([5,7] if prerequisite=='rdma-mapped18-probe' else list(range(8)))
        result['rdma_devices'] = rdma_ids
        code,_ = run(['docker','container','inspect',name],capture=True,allowed=(0,1))
        assert code==1
        stage = 'occupancy_before_build'
        idle,observed = occupancy()
        result['pre_build_occupancy'] = observed
        assert idle,'selected_devices_not_idle'
        with receipt.open('x',encoding='utf-8') as output: json.dump(dict(result,status='started'),output)
        claimed = True
        stage = 'create_backend_container'
        owned = True
        run(['bash',launcher,'run','--image',previous['image_id'],'--name',name,'--devices','0,1',
            '--data-dir',data,'--urma-lib-dir','/usr/lib64','--urma-devices','--rdma-devices',','.join(map(str,rdma_ids)),
            '--rdma-provider','/usr/lib64/libhrn5-rdmav34.so'],timeout=90)
        _,text = run(['docker','container','inspect',name],capture=True)
        container = json.loads(text)[0]
        assert container['Image']==previous['image_id'] and container['State']['Running']
        assert not container['HostConfig']['Privileged'] and not container['HostConfig'].get('CapAdd')
        assert {item['PathOnHost'] for item in container['HostConfig']['Devices']}=={item['PathOnHost'] for item in original['HostConfig']['Devices']}
        def mounts(items): return {(item['Destination'],item['Source'],item['RW']) for item in items if item['Destination']!='/opt/arcvexa/run'}
        assert mounts(container['Mounts'])==mounts(original['Mounts'])
        result.update(image_id=container['Image'],mount_validation_passed=True)
        execute = ['bash',launcher,'exec','--name',name,'--','timeout','--signal=TERM','--kill-after=30s']
        run(execute+['60','python','-c',"from pathlib import Path; assert Path('REVISION').read_text().strip()=="+repr(RUNTIME)],timeout=90)
        stage = 'install_and_import_'+backend
        install = execute+['3600','bash','tools/docker/install_backends.sh','--install','--profile',backend,
            '--pip-proxy','http://141.1.209.5:9999','--pip-timeout','120','--conda-insecure']
        for host in ('pypi.org','files.pythonhosted.org','download.pytorch.org','download-r2.pytorch.org'):
            install+=['--pip-trusted-host',host]
        run(install,timeout=3660)
        result['native_install_and_import_passed'] = True
        stage = 'occupancy_before_api_test'
        idle,observed = occupancy()
        result['pre_test_occupancy'] = observed
        assert idle,'selected_devices_not_idle'
        with socket.socket() as probe: probe.bind(('127.0.0.1',29871))
        stage = 'api_ep2_dispatch_combine'
        case = dict(name='docker-'+backend+'-api-ep2',workload=backend,operation='dispatch-combine',timeout=540,
            input=dict(source='synthetic',tokens_per_rank=32,hidden_size=4096,num_experts=2,topk=2,dtype='bfloat16',
                       seed=20261204,weights='uniform',routing=dict(pattern='balanced',distinct_ranks=True)),
            execution=dict(nproc_per_node=2,first_npu=0,master_port=29871,warmup=1,iterations=3,alignment='none'))
        (data/'scripts').mkdir(exist_ok=True)
        (data/'scripts/api-smoke.json').write_text(json.dumps(dict(cases=[case]),indent=2),encoding='utf-8')
        result.update(npu_tests_run=True,fixture=case['input'],execution=case['execution'])
        run(execute+['600','python','arcvexa','batch','/opt/arcvexa/run/scripts/api-smoke.json',
                     '--output','/opt/arcvexa/run/api-smoke'],timeout=650)
        summaries = list((data/'api-smoke').glob('*/summary.json'))
        assert len(summaries)==1
        records = json.loads(summaries[0].read_text())
        ranks = records[0]['nodes'][0].get('operator_results',[])
        result['rank_statuses'] = [dict(rank=item['rank'],status=item['status'],cleanup=item['cleanup']) for item in ranks]
        assert records[0]['status']=='passed' and len(ranks)==2
        assert all(item['status']=='passed' and item['cleanup']=='completed' for item in ranks)
        result.update(status='passed',api_smoke_passed=True,summary=str(summaries[0]))
    except Exception as error:
        result.update(status='failed',failed_stage=stage,error_type=type(error).__name__,
                      exit_code=getattr(error,'returncode',None),partial_work_preserved=True)
    finally:
        if owned:
            try:
                run(['docker','stop','--time','30',name],timeout=60)
                result['owned_container_stopped']=True
            except Exception as error:
                result.update(status='failed',owned_container_stopped=False,cleanup_error_type=type(error).__name__)
        if log:
            try:
                idle,observed=occupancy(wait=30)
                result['post_test_occupancy']=observed
                if not idle: result.update(status='failed',occupancy_after_failed=True)
            except Exception as error:
                result.update(status='failed',occupancy_error_type=type(error).__name__)
        if claimed:
            temp=receipt.with_suffix('.tmp')
            temp.write_text(json.dumps(result,indent=2),encoding='utf-8')
            os.replace(temp,receipt)
        if log:
            log.close()
            (ROOT/'run/scripts'/('green-docker-api-'+backend+'_final.log')).write_bytes(log_path.read_bytes())
        print(json.dumps(result,ensure_ascii=True))
    return 0 if result['status']=='passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
