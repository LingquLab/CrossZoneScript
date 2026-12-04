"""Save each phase once, poll64-card occupancy every60seconds, never replay tests."""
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
STATE=Path('evidence/metadata-packed/81e785dc30f1785fbf936c9af59ed19940a636f3/perf')
SHA='81e785dc30f1785fbf936c9af59ed19940a636f3'
PYTHONS=dict(historical='/deepep-test/timer-env-main/bin/python',patched=f'/deepep-test/metadata-packed-env/{SHA}/bin/python')
ORDER=('historical','patched','patched','historical')


def save(name,value):
    (STATE/name).write_text(json.dumps(value,indent=2))


def call(node,action,options):
    try:
        source=(HERE/'remote.py').read_text();compile(source,'metaopt_remote.py','exec')
        python=PYTHONS[options['arm']] if action=='audit' else '/usr/local/python3.12.13/bin/python'
        shell='source /usr/local/Ascend/cann/set_env.sh\nexport LD_LIBRARY_PATH=/usr/local/python3.12.13/lib/python3.12/site-packages/torch/lib:/usr/local/python3.12.13/lib/python3.12/site-packages/torch_npu/lib:${LD_LIBRARY_PATH:-}\n'
        shell+=python+' -I -c '+shlex.quote(source)+' '+action
        client=connect(HOSTS[node])
        try:
            result=execute(client,'docker exec -i deepep_test bash -lc '+shlex.quote(shell),
                json.dumps(dict(**options,node_rank=node)).encode(),timeout=1590 if action=='run' else 240)
        finally:client.close()
        return dict(host=HOSTS[node],**result)
    except Exception as error:
        return dict(host=HOSTS[node],ok=False,error=type(error).__name__)


def parallel(action,options,nodes=range(8)):
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        rows=list(pool.map(lambda node:call(node,action,options),nodes))
    return dict(all_ok=all(row.get('ok') for row in rows),results=rows)


def wait_idle():
    deadline=time.monotonic()+3600;rounds=0
    def one(host):
        try:
            client=connect(host)
            try:result=execute(client,'python3 -c '+shlex.quote(IDLE),timeout=30)
            finally:client.close()
            return dict(host=host,**result)
        except Exception as error:return dict(host=host,ok=False,error=type(error).__name__)
    while True:
        start=time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,HOSTS))
        rounds+=1
        idle=all(row.get('ok') for row in rows)
        save('latest-occupancy.json',dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            rounds=rounds,interval_seconds=60,all_64_devices_idle=idle,health_warnings_ignored=True,results=rows))
        if idle:return True
        if time.monotonic()>=deadline:return False
        time.sleep(max(0,min(60-(time.monotonic()-start),deadline-time.monotonic())))


def collect(request):
    block=request['block'];path=STATE/f'collect_{block}.json'
    if path.exists() and json.loads(path.read_text())['all_ok']:
        return json.loads(path.read_text())
    value=dict(**request,**parallel('collect',request))
    save(f'collect_{block}.json',value)
    assert value['all_ok'],'Inspect saved collection; recovering saved parsing does not rerun tests'
    return value


def compact(value):
    return {**{k:v for k,v in value.items() if k!='results'},
        'results':[{k:v for k,v in row.items() if k!='ranks'} for row in value['results']]}


def main(options):
    STATE.mkdir(parents=True,exist_ok=True)
    action=options['action']
    if action=='prepare':
        assert json.loads(Path('evidence/metadata-packed/81e785dc30f1785fbf936c9af59ed19940a636f3/build.json').read_text())['ok']
        assert not (STATE/'identity.json').exists(),'Inspect saved preparation'
        identity=dict(experiment_id='metadata-packed-queued-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
        save('identity.json',identity)
        files={name:(HERE/name).read_text() for name in ('benchmark.py','analyze.py','kernel_analysis.py','reference_test_mega_moe_perf.py','AGENTS.md')}
        payload=dict(**identity,files=files,sha256={name:hashlib.sha256(value.encode()).hexdigest() for name,value in files.items()})
        result=call(2,'prepare',payload);save('prepare.json',result)
        assert result.get('ok'),'Inspect saved preparation result'
        return result
    assert json.loads((STATE/'prepare.json').read_text())['ok']
    identity=json.loads((STATE/'identity.json').read_text())
    if action=='deploy':
        assert not (STATE/'deploy.started.json').exists(),'Inspect saved deployment effects'
        save('deploy.started.json',identity)
        result=parallel('deploy',identity);save('deploy.json',result)
        assert result['all_ok'],'Inspect saved deployment results; do not replay'
        return result
    block=options['block'];assert isinstance(block,int) and 0<=block<4
    request=dict(**identity,block=block,arm=ORDER[block])
    if action=='block':
        assert json.loads((STATE/'deploy.json').read_text())['all_ok']
        assert not (STATE/f'block_{block}.started.json').exists(),'Read saved run effects; do not replay'
        if block:assert json.loads((STATE/f'block_{block-1}.json').read_text())['all_ok']
        audit=parallel('audit',request);save(f'audit_{block}.json',audit)
        assert audit['all_ok'],'Runtime identity audit failed before NPU work'
        if not wait_idle():return dict(status='WAITING_FOR_IDLE',next_block=block,interval_seconds=60)
        save(f'block_{block}.started.json',request)
        result=dict(**request,**parallel('run',request));save(f'block_{block}.json',result)
        assert result['all_ok'],'Inspect saved run logs; do not replay'
        parsed=collect(request)
        return dict(**compact(result),collection=compact(parsed))
    if action=='collect':
        assert json.loads((STATE/f'block_{block}.json').read_text())['all_ok']
        return compact(collect(request))
    if action=='diagnose':
        result=dict(**request,**parallel('diagnose',request));save(f'diagnostics_{block}.json',result)
        return result
    raise ValueError(action)


if __name__=='__main__':
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    print(json.dumps(main(json.loads(parser.parse_args().args_file.read_text()))))
