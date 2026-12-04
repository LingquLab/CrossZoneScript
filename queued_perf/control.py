"""Original main-timer vs current no-extraction control under the user's queued protocol."""
import argparse
import concurrent.futures
import datetime
import hashlib
import json
import logging
from pathlib import Path
import shlex
import sys
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'route_allgather'))
from prepare import HOSTS,connect,execute
from run import IDLE
STATE=Path('evidence/queued-perf-v2')
ORDER=('historical','current','current','historical')
PYTHONS=dict(historical='/deepep-test/timer-env-main/bin/python',
    current='/deepep-test/internal-allgather-env/cfded8498a5aa0aefd58985f93bbf8a8f3af9a64/bin/python')


def save(name,value):(STATE/name).write_text(json.dumps(value,indent=2))


def call(node,action,options):
    host=HOSTS[node]
    try:
        source=(HERE/'remote.py').read_text();compile(source,'queued_perf_remote.py','exec')
        python=PYTHONS[options['arm']] if action=='audit' else '/usr/local/python3.12.13/bin/python'
        shell='source /usr/local/Ascend/cann/set_env.sh\nexport LD_LIBRARY_PATH=/usr/local/python3.12.13/lib/python3.12/site-packages/torch/lib:/usr/local/python3.12.13/lib/python3.12/site-packages/torch_npu/lib:${LD_LIBRARY_PATH:-}\n'+python+' -I -c '+shlex.quote(source)+' '+action
        command='docker exec -i deepep_test bash -lc '+shlex.quote(shell)
        client=connect(host)
        try:value=execute(client,command,json.dumps(dict(**options,node_rank=node)).encode(),timeout=1590 if action=='run' else 180)
        finally:client.close()
        return dict(host=host,**value)
    except Exception as error:return dict(host=host,ok=False,error=type(error).__name__)


def parallel(action,options):
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        rows=list(pool.map(lambda node:call(node,action,options),range(8)))
    return dict(all_ok=all(row.get('ok') for row in rows),results=rows)


def wait_idle():
    deadline=time.monotonic()+3600;rounds=0
    def one(host):
        try:
            client=connect(host)
            try:return dict(host=host,**execute(client,'python3 -c '+shlex.quote(IDLE),timeout=30))
            finally:client.close()
        except Exception as error:return dict(host=host,ok=False,error=type(error).__name__)
    while True:
        start=time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,HOSTS))
        rounds+=1
        value=dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),rounds=rounds,interval_seconds=60,
                   health_warnings_ignored=True,all_64_devices_idle=all(row.get('ok') for row in rows),results=rows)
        save('latest-occupancy.json',value)
        if value['all_64_devices_idle']:return True
        if time.monotonic()>=deadline:return False
        time.sleep(min(60,max(0,60-(time.monotonic()-start)),max(0,deadline-time.monotonic())))


if __name__=='__main__':
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    options=json.loads(parser.parse_args().args_file.read_text());STATE.mkdir(parents=True,exist_ok=True)
    action=options['action']
    if action=='prepare':
        assert not (STATE/'identity.json').exists(),'Inspect previous preparation instead of replay'
        identity=dict(experiment_id='queued-baselines-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
        save('identity.json',identity)
        files={name:(HERE/name).read_text() for name in ('benchmark.py','analyze.py','reference_test_mega_moe_perf.py','AGENTS.md')}
        payload=dict(**identity,files=files,sha256={name:hashlib.sha256(text.encode()).hexdigest() for name,text in files.items()})
        result=call(2,'prepare',payload);save('prepare.json',result)
        assert result.get('ok'),'Inspect saved preparation result'
    else:
        assert json.loads((STATE/'prepare.json').read_text())['ok']
        identity=json.loads((STATE/'identity.json').read_text())
        if action=='block':
            block=options['block'];assert isinstance(block,int) and 0<=block<4
            arm=ORDER[block];request=dict(**identity,block=block,arm=arm)
            assert not (STATE/f'block_{block}.started.json').exists(),'Inspect previous run before replay'
            if block:assert json.loads((STATE/f'block_{block-1}.json').read_text())['all_ok']
            audit=parallel('audit',request);save(f'audit_{block}.json',audit)
            assert audit['all_ok'],'Package audit failed; NPU work not started'
            if not wait_idle():
                print(json.dumps(dict(status='WAITING_FOR_IDLE',next_block=block,interval_seconds=60)));sys.exit(0)
            save(f'block_{block}.started.json',request)
            result=dict(**request,**parallel('run',request));save(f'block_{block}.json',result)
            assert result['all_ok'],'Read saved logs without replay'
        elif action=='diagnose':
            block=options['block'];request=dict(**identity,block=block,arm=ORDER[block])
            result=dict(**request,**parallel('diagnose',request))
            save(f'diagnostics_{block}.json',result)
        elif action=='collect_missing':
            block=options['block'];request=dict(**identity,block=block,arm=ORDER[block])
            result=json.loads((STATE/f'collect_{block}.json').read_text())
            assert not result['all_ok']
            assert not (STATE/f'collect_{block}_recovery.started.json').exists(),'Inspect previous recovery before replay'
            pending=[]
            for node,row in enumerate(result['results']):
                if not row.get('ok'):
                    assert row.get('error')=='AuthenticationException' and 'command_exit_code' not in row
                    pending.append(node)
            save(f'collect_{block}_recovery.started.json',dict(**request,pending=pending))
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(pending)) as pool:
                values=list(pool.map(lambda node:(node,call(node,'collect',request)),pending))
            for node,row in values:result['results'][node]=row
            result['all_ok']=all(row.get('ok') for row in result['results'])
            save(f'collect_{block}_recovery.json',result)
            assert result['all_ok'],'Inspect saved recovery results before continuing'
            result=dict(**request,all_ok=True,results=[{key:value for key,value in row.items() if key!='ranks'} for row in result['results']])
        elif action=='collect':
            block=options['block'];request=dict(**identity,block=block,arm=ORDER[block])
            assert json.loads((STATE/f'block_{block}.json').read_text())['all_ok']
            assert not (STATE/f'collect_{block}.started.json').exists(),'Inspect prior collection before replay'
            save(f'collect_{block}.started.json',request)
            result=dict(**request,**parallel('collect',request));save(f'collect_{block}.json',result)
            assert result['all_ok'],'Inspect saved collection results'
            result=dict(**request,all_ok=True,results=[{key:value for key,value in row.items() if key!='ranks'} for row in result['results']])
        else:raise ValueError(action)
    print(json.dumps(result))
