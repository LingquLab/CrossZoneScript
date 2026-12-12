"""双机功能验证。所有节点持有设备锁并就绪后，才共同进入TileXR通信域。"""
import concurrent.futures
from contextlib import ExitStack
import fcntl
import hashlib
import json
from pathlib import Path
import re
import shlex
import socket
import subprocess
import time
import types

helpers=types.ModuleType('single_node_helpers')
exec(compile(COMMON,'single-node-common','exec'),helpers.__dict__)
host=CONFIG['host']
node=CONFIG['node']
hosts=CONFIG['hosts']
world=len(hosts)*8
assert world in (16,32) and host==hosts[node]
helpers.HOST=host
helpers.CID='deepep-tilexr-pr3'
execute,image=helpers.runtime()
if CONFIG.get('candidate'):
    build=json.loads((Path(CONFIG['host_work'])/'build-result.json').read_text())
    assert build['candidate']==CONFIG['candidate'] and build['wheel_sha256']==CONFIG['wheel_sha256']
    wheel=Path(CONFIG['host_work'])/'wheels'/Path(build['wheel']).name
    assert hashlib.sha256(wheel.read_bytes()).hexdigest()==CONFIG['wheel_sha256']
local=Path('/run')/helpers.CID/'out'/CONFIG['run_id']
local.mkdir()
control=Path(CONFIG['control'])
identity=hashlib.sha256(json.dumps({k:v for k,v in CONFIG.items() if k not in ('host','node')},
                                  sort_keys=True).encode()).hexdigest()
ready=control/f'node{node}-ready.json'
result_file=control/f'node{node}-result.json'
failed_file=control/f'node{node}-failed.json'


def write(path,data):
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(data,indent=2)+'\n')
    temp.replace(path)


def main():
    with ExitStack() as locks:
        for index in range(8):
            lock=locks.enter_context((Path('/run/lock')/f'tilexr-npu-{index}.lock').open('a+'))
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        before=helpers.occupancy()
        assert all(value=='idle' for value in before.values()),'NPU cards are busy or indeterminate'
        if node==0:
            for port in (CONFIG['bootstrap_port'],CONFIG['bootstrap_port']+CONFIG['domain']):
                with socket.socket() as check:
                    check.bind((host,port))
        write(ready,dict(host=host,node=node,identity=identity,image=image,occupancy=before))
        release=control/'release.json'
        deadline=time.monotonic()+150
        while not release.is_file():
            assert not list(control.glob('node*-failed.json')),'peer failed during preparation'
            if node==0:
                records=[control/f'node{i}-ready.json' for i in range(len(hosts))]
                if all(p.is_file() for p in records):
                    for i,path in enumerate(records):
                        data=json.loads(path.read_text())
                        assert data['node']==i and data['host']==hosts[i]
                        assert data['identity']==identity and data['image']==image
                    write(release,dict(identity=identity))
                    break
            assert time.monotonic()<deadline,'peer readiness timeout'
            time.sleep(.5)
        assert json.loads(release.read_text())['identity']==identity
        assert all(value=='idle' for value in helpers.occupancy().values()),'cards occupied before launch'
        urma=CONFIG['transport']=='urma'
        args=[CONFIG.get('python','/opt/pr3/venv/bin/python3'),
              CONFIG.get('test_source','/opt/pr3/DeepGEMM-Ascend')+'/tests/test_mega_moe.py',
              '--num-processes','8','--hidden','5120','--intermediate-hidden','2304',
              '--num-experts','384','--num-topk','6','--num-shared-experts','1',
              '--activation-clamp','10','--num-tokens','32','--routing','balanced',
              '--low-latency','1','--combine-policy','urma-v0' if urma else 'mte',
              '--comm-backend','tilexr','--tilexr-source','/opt/pr3/TileXR/source',
              '--tilexr-install','/opt/pr3/TileXR/install','--tilexr-domain',str(CONFIG['domain']),
              '--tilexr-rounds','3','--skip-prof','--skip-baseline','--clock-align','0',
              '--align-mode','at-first','--op-mode','full','--samples-dir',
              '/run/pr3-out/'+CONFIG['run_id']+'/samples']
        if urma:
            args+=['--dispatch-urma-write','--urma-ports','6']
        environment=['env','MASTER_ADDR='+hosts[0],'MASTER_PORT='+str(CONFIG['bootstrap_port']),
                     'WORLD_SIZE='+str(len(hosts)),'RANK='+str(node),'OMP_NUM_THREADS=1',
                     'DG_JIT_CACHE_DIR=/run/pr3-out/'+CONFIG['run_id']+'/jit']
        setup='set -e; source /opt/pr3/runtime.env.sh; cd /opt/pr3; '
        if CONFIG.get('python_site'):
            setup+='export PYTHONPATH='+shlex.quote(CONFIG['python_site']+':/usr/local/python3.12.16/lib/python3.12/site-packages')+'; '
        shell=setup+shlex.join(environment+args)
        log=local/'worker.log'
        with log.open('wb') as stream:
            proc=subprocess.run(execute+['/usr/bin/timeout','-k','20s','900s',
                                         '/bin/bash','--noprofile','--norc','-c',shell],
                                stdin=subprocess.DEVNULL,stdout=stream,stderr=stream,timeout=950)
        after=helpers.occupancy()
        for _ in range(6):
            if all(value=='idle' for value in after.values()):
                break
            time.sleep(2)
            after=helpers.occupancy()
        rows=[]
        if proc.returncode==0:
            for rank in range(node*8,(node+1)*8):
                path=local/'samples'/f'rank{rank:04d}_tilexr_dispatch.json'
                values=json.loads(path.read_text())
                assert len(values)==1
                row=values[0]
                assert row['rank']==rank and row['world_size']==world and row['rounds']==3
                assert row['tokens_per_rank']==32 and row['op_mode']=='full'
                assert row['validation_control']=='tilexr-bootstrap' and not row['torch_process_group_initialized']
                assert row['cleanup_completed'] and not row.get('clock_align')
                assert all(row[key]=='PASS' for key in ('finite_output','repeated_output','expert_counts'))
                assert row['dispatch']==('tilexr-udma-write' if urma else 'tilexr-mte')
                assert row['combine']==('tilexr-urma-v0' if urma else 'mte')
                record=dict(rank=rank,output_sha256=row['output_sha256'])
                if urma:
                    assert row['mte_combine_reference']=='PASS' and sum(row['urma_rows'])>0
                    transport=row['transport_info']
                    assert transport['six_port_qps']==world+32 and transport['two_port_qps']==0
                    assert transport['endpoint_widths']==[6] and transport['protocol_version']==2
                    record.update(urma_rows=sum(row['urma_rows']),transport=transport)
                rows.append(record)
        report=dict(host=host,node=node,image=image,candidate=CONFIG.get('candidate','2ff3f36a450a721cce0439cbf674c31a67ec8a6d'),
                    wheel_sha256=CONFIG.get('wheel_sha256'),world_size=world,rounds=3,transport=CONFIG['transport'],
                    run_dir=str(local),log=str(log),exit_code=proc.returncode,ranks_verified=len(rows),
                    occupancy_before=before,occupancy_after=after,records=rows,npu_workloads_started=True)
        report['status']='PASS' if proc.returncode==0 and all(v=='idle' for v in after.values()) else 'FAIL'
        if proc.returncode:
            report['diagnostics']=[line.strip()[:500] for line in log.read_text(errors='replace').splitlines()
                                   if re.search(r'error:|Error:|Exception:|failed:|AssertionError',line)][:4]
        write(result_file,report)
        print(json.dumps(report),flush=True)
        assert report['status']=='PASS',f'EP{world} worker failed; inspect '+str(result_file)


try:
    main()
except Exception as error:
    write(failed_file,dict(host=host,error=type(error).__name__+' '+str(error)[:1200]))
    raise
