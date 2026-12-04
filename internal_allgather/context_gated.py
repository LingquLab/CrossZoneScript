"""Same candidate and benchmark, with a host Store barrier after device-context readiness."""
import concurrent.futures
import hashlib
import importlib.util
import json
import logging
from pathlib import Path
import shlex
import time

RUNNER = r'''import argparse
import datetime
from pathlib import Path
import sys
import torch
import torch.distributed as dist
import torch.multiprocessing as mp
from deep_gemm.testing.envs import init_dist as original_init

def ready_init(local, count, seed=0):
    print(f'CONTEXT_BEGIN local={local}',flush=True)
    rank,world,group=original_init(local,count,seed)
    assert world==64
    warm=torch.zeros(1,dtype=torch.float32,device=f'npu:{local}')
    torch.npu.synchronize()
    print(f'CONTEXT_READY rank={rank}',flush=True)
    store=dist.distributed_c10d._get_default_store()
    store.set(f'internal_context_ready_{rank}','1')
    store.wait([f'internal_context_ready_{r}' for r in range(world)],datetime.timedelta(seconds=300))
    print(f'ALL_CONTEXTS_READY rank={rank}',flush=True)
    return rank,world,group

def worker(local,mode,output):
    if mode=='preflight':
        rank,world,group=ready_init(local,8)
        value=torch.tensor([float(rank+1)],dtype=torch.float32,device='npu')
        dist.all_reduce(value,group=group)
        torch.npu.synchronize()
        assert value.item()==2080
        dist.barrier(group)
        dist.destroy_process_group()
    else:
        sys.path.insert(0,'/deepep-test/internal-allgather-src/cfded8498a5aa0aefd58985f93bbf8a8f3af9a64/tests')
        import test_mega_moe_internal_allgather as benchmark
        benchmark.init_dist=ready_init
        options=argparse.Namespace(num_processes=8,num_tokens=1024,hidden=5120,intermediate_hidden=2304,
            num_experts=384,num_topk=6,num_shared_experts=1,routing='balanced',warmup=5,iterations=20,
            trace=True,output_dir=Path(output))
        benchmark.worker(local,options)

if __name__=='__main__':
    mp.spawn(worker,args=(sys.argv[1],sys.argv[2]),nprocs=8)
    print('EP64_HCCL_MIN_OK' if sys.argv[1]=='preflight' else 'EP64_BENCHMARK_OK',flush=True)
'''

REMOTE_PATCH = r'''
def staged(action,options):
    sha,node,run_id=options['candidate_commit'],options['node_rank'],options['run_id']
    if action=='preflight':
        parent=Path('/deepep-test/internal-allgather-preflight')/run_id/f'node_{node}'
    else:
        parent=Path('/deepep-test/internal-allgather-runs')/run_id/f'node_{node}'
    parent.mkdir(parents=True,exist_ok=False)
    script=parent/'context_gated_runner.py'
    script.write_text(options['runner'])
    config={key:value for key,value in options.items() if key!='runner'}
    config['runner_sha256']=hashlib.sha256(options['runner'].encode()).hexdigest()
    config['context_ready_host_barrier']=True
    (parent/'run-config.json').write_text(json.dumps(config,indent=2))
    python=Path('/deepep-test/internal-allgather-env')/sha/'bin/python'
    limit=600 if action=='preflight' else 1500
    port=30162 if action=='preflight' else 30172
    command=' '.join([str(python),'-I -u',str(script),action,str(parent/'results')])
    shell='\n'.join(['set -e','source /usr/local/Ascend/cann/set_env.sh',
        'unset PYTHONHOME PYTHONPATH DG_JIT_CACHE_DIR DJ_JIT_CACHE_DIR',
        'export LD_LIBRARY_PATH=/usr/local/python3.12.13/lib/python3.12/site-packages/torch/lib:/usr/local/python3.12.13/lib/python3.12/site-packages/torch_npu/lib:${LD_LIBRARY_PATH:-}',
        f'export MASTER_ADDR=141.61.54.180 MASTER_PORT={port} WORLD_SIZE=8 RANK={node}',
        'export HCCL_SOCKET_IFNAME="=enp35s0f2" GLOO_SOCKET_IFNAME=enp35s0f2 ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7',
        'export DG_JIT_CACHE_DIR='+str(parent/'jit'),
        f'exec timeout --signal=TERM --kill-after=20s {limit} '+command])
    log=parent/'test.log'
    with log.open('w') as stream:
        p=subprocess.run(['bash','-lc',shell],stdout=stream,stderr=subprocess.STDOUT,timeout=limit+30)
    (parent/'exit-code.txt').write_text(str(p.returncode))
    content=log.read_text(errors='replace')
    expected='EP64_HCCL_MIN_OK' if action=='preflight' else 'EP64_BENCHMARK_OK'
    result=dict(ok=p.returncode==0 and expected in content,test_exit_code=p.returncode,
        run_directory=str(parent),log=str(log),context_ready_count=content.count('CONTEXT_READY rank='),
        all_contexts_ready_count=content.count('ALL_CONTEXTS_READY rank='),
        summary_count=len(list((parent/'results').glob('rank*_allgather_summary.json'))))
    (parent/'run-result.json').write_text(json.dumps(result))
    return result

if __name__=='__main__':
    try:
        action,options=sys.argv[1],json.loads(sys.argv[2])
        result=staged(action,options) if action in ('preflight','run') else collect(options)
        print(json.dumps(result))
    except Exception as error:
        print(json.dumps(dict(ok=False,reason=type(error).__name__,detail=str(error)[:350])))
        sys.exit(1)
'''


def main():
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    root=Path('runs/ep64-internal-route-watch-test/1/execution/source/internal_allgather')
    path=root/'watch_and_test.py'
    assert hashlib.sha256(path.read_bytes().replace(b'\r\n',b'\n')).hexdigest()=='2b01a728cef38971e2bd09243cce20bc45b5b0484016b8dad0c43f7cc2b4c882'
    original=(root/'remote_test.py').read_bytes().replace(b'\r\n',b'\n')
    assert hashlib.sha256(original).hexdigest()=='71561a5b5b97a154dad286c671b040cf58c700bc7879e343a6ef26a51cc4c37a'
    remote=original.decode().rsplit("\nif __name__ == '__main__':",1)[0]+REMOTE_PATCH
    compile(remote,'context_gated_remote.py','exec')
    spec=importlib.util.spec_from_file_location('saved_internal_watch',path)
    watch=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(watch)
    assert json.loads((watch.STATE/'device7-context.json').read_text())['ok']
    assert json.loads((watch.STATE/'audit.json').read_text())['all_ok']
    identity=dict(run_id=json.loads((watch.STATE/'identity.json').read_text())['run_id']+'-context-gated')
    saved_identity=watch.STATE/'context-gated-identity.json'
    if saved_identity.exists():
        assert json.loads(saved_identity.read_text())==identity
    else:
        assert not (watch.STATE/'run.started.json').exists()
        watch.save(saved_identity.name,identity)

    def call(node,host,action,current):
        try:
            options=dict(**current,candidate_commit=watch.COMMIT,node_rank=node)
            if action in ('preflight','run'):
                options['runner']=RUNNER
            python='/deepep-test/internal-allgather-env/'+watch.COMMIT+'/bin/python'
            command='docker exec deepep_test '+python+' -c '+shlex.quote(remote)+' '+action+' '+shlex.quote(json.dumps(options))
            client=watch.connect(host)
            try:
                value=watch.execute(client,command,timeout=1590 if action=='run' else 690 if action=='preflight' else 300)
            finally:
                client.close()
            return dict(host=host,**value)
        except Exception as error:
            return dict(host=host,ok=False,error=type(error).__name__)

    def parallel(action,current,stage=None):
        stage=stage or action
        assert not (watch.STATE/(stage+'.started.json')).exists(),'Inspect prior effects before replay'
        watch.save(stage+'.started.json',dict(action=action,**current))
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            rows=list(pool.map(lambda item:call(item[0],item[1],action,current),enumerate(watch.HOSTS)))
        value=dict(action=action,all_ok=all(row.get('ok') for row in rows),results=rows,**current)
        watch.save(stage+'.json',value)
        return value

    watch.call=call
    watch.parallel=parallel
    deadline=time.monotonic()+3600
    for action,stage in (('preflight','preflight_context_gated'),('run','run')):
        saved=watch.STATE/(stage+'.json')
        if saved.exists():
            assert json.loads(saved.read_text())['all_ok'],'Diagnose failed stage without replay'
            continue
        assert not (watch.STATE/(stage+'.started.json')).exists(),'Inspect incomplete effects'
        if not watch.wait_idle(deadline,'waiting_before_'+stage):
            return dict(**identity,status='WAITING_FOR_IDLE',next_phase=stage,interval_seconds=60,health_warnings_ignored=True)
        result=parallel(action,identity,stage)
        assert result['all_ok'],'Read saved '+stage+' results without replay'
    return watch.collect(identity)


if __name__=='__main__':
    print(json.dumps(main()))
