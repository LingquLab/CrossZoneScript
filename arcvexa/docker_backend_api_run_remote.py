"""仅继续已构建容器的API测试；前次必须止于占用门禁且从未执行算子。"""
import datetime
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
    receipt = state/('api-'+backend+'-run.json')
    previous = json.loads((state/('api-'+backend+'.json')).read_text())
    name = previous['container']
    data = ROOT/'run/docker'/(RUNTIME[:12]+'-api-'+backend)
    launcher = ROOT/'.arcvexa/docker-tooling'/TOOLING/'tools/docker/container.sh'
    result = dict(status='failed',phase='backend-api-run',backend=backend,runtime_candidate=RUNTIME,
                  host_tooling_commit=TOOLING,container=name,native_build_reused=True,image_rebuilt=False,npu_tests_run=False)
    stage = 'validate_saved_build'
    claimed = False
    started = False
    log = None
    container_id = ''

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
            raise subprocess.CalledProcessError(p.returncode,'scoped-built-api-run-command')
        return p.returncode,out.decode().strip() if capture else ''

    def occupancy(wait=0):
        inventory = dict(version=1,defaults=dict(devices=[0,1],probe_timeout_seconds=15),environments=[dict(name='api-run-local',ssh='local')])
        checker = ROOT/'.arcvexa/packages/docker'/RUNTIME[:12]/'unpacked/check_npu_status.py'
        p = subprocess.run([sys.executable,str(checker),'-','--wait-timeout',str(wait),'--interval','5'],
            input=json.dumps(inventory).encode(),stdout=subprocess.PIPE,stderr=log,timeout=wait+60)
        assert p.returncode in (0,1,3)
        report = json.loads(p.stdout)
        return p.returncode==0 and report['safe_to_use'],[dict(id=item['id'],state=item['state']) for item in report['environments'][0]['devices']]

    def process_ownership():
        observed=[]
        for device in (0,1):
            _,text=run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture=True,timeout=15)
            for pid in sorted({int(value) for value in re.findall(r'Process id\s*:\s*(\d+)',text)})[:16]:
                folder=Path('/proc')/str(pid)
                item=dict(device=device,pid=pid,host_process_present=folder.exists(),belongs_to_test_container=None)
                try:
                    item['belongs_to_test_container']=container_id in (folder/'cgroup').read_text()
                    item['process_name']=(folder/'comm').read_text().strip()[:80]
                except (FileNotFoundError,ProcessLookupError,PermissionError): pass
                observed.append(item)
        return observed

    try:
        assert os.geteuid()==0 and not receipt.exists() and data.is_dir()
        assert name=='arc-vexa-docker-'+RUNTIME[:12]+'-api-'+backend
        assert previous['status']=='failed' and previous['failed_stage']=='occupancy_before_api_test'
        assert previous['native_install_and_import_passed'] and not previous['npu_tests_run'] and previous['owned_container_stopped']
        assert previous['host_tooling_commit']==TOOLING and previous['runtime_candidate']==RUNTIME
        stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        log_path=ROOT/'run/scripts'/('green-docker-api-'+backend+'-run_'+stamp+'.log')
        log=log_path.open('xb')
        result['logs']=str(log_path)
        _,text=run(['docker','container','inspect',name],capture=True)
        container=json.loads(text)[0]
        container_id=container['Id']
        assert container['State']['Status']=='exited' and container['Image']==previous['image_id']
        result['image_id']=container['Image']
        with receipt.open('x',encoding='utf-8') as output: json.dump(dict(result,status='started'),output)
        claimed=True
        stage='occupancy_before_start'
        idle,observed=occupancy()
        result['pre_start_occupancy']=observed
        if not idle: result['blocking_processes']=process_ownership()
        assert idle,'selected_devices_not_idle'
        stage='start_built_container'
        started=True
        run(['docker','start',name],timeout=60)
        stage='occupancy_before_api_test'
        idle,observed=occupancy()
        result['pre_test_occupancy']=observed
        if not idle: result['blocking_processes']=process_ownership()
        assert idle,'selected_devices_not_idle'
        with socket.socket() as probe: probe.bind(('127.0.0.1',29871))
        execute=['bash',launcher,'exec','--name',name,'--','timeout','--signal=TERM','--kill-after=30s']
        case=dict(name='docker-'+backend+'-api-ep2',workload=backend,operation='dispatch-combine',timeout=540,
            input=dict(source='synthetic',tokens_per_rank=32,hidden_size=4096,num_experts=2,topk=2,dtype='bfloat16',
                       seed=20261204,weights='uniform',routing=dict(pattern='balanced',distinct_ranks=True)),
            execution=dict(nproc_per_node=2,first_npu=0,master_port=29871,warmup=1,iterations=3,alignment='none'))
        (data/'scripts').mkdir(exist_ok=True)
        (data/'scripts/api-run.json').write_text(json.dumps(dict(cases=[case]),indent=2),encoding='utf-8')
        stage='api_ep2_dispatch_combine'
        result.update(npu_tests_run=True,fixture=case['input'],execution=case['execution'])
        run(execute+['600','python','arcvexa','batch','/opt/arcvexa/run/scripts/api-run.json','--output','/opt/arcvexa/run/api-run'],timeout=650)
        summaries=list((data/'api-run').glob('*/summary.json'))
        assert len(summaries)==1
        records=json.loads(summaries[0].read_text())
        ranks=records[0]['nodes'][0].get('operator_results',[])
        result['rank_statuses']=[dict(rank=item['rank'],status=item['status'],cleanup=item['cleanup']) for item in ranks]
        assert records[0]['status']=='passed' and len(ranks)==2
        assert all(item['status']=='passed' and item['cleanup']=='completed' for item in ranks)
        result.update(status='passed',api_smoke_passed=True,summary=str(summaries[0]))
    except Exception as error:
        result.update(status='failed',failed_stage=stage,error_type=type(error).__name__,exit_code=getattr(error,'returncode',None),partial_work_preserved=True)
    finally:
        if started:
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
            (ROOT/'run/scripts'/('green-docker-api-'+backend+'-run_final.log')).write_bytes(log_path.read_bytes())
        print(json.dumps(result,ensure_ascii=True))
    return 0 if result['status']=='passed' else 1


if __name__=='__main__':
    raise SystemExit(main())
