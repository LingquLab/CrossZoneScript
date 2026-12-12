"""在已部署的65容器执行一次8p full MTE功能校验。"""
import concurrent.futures
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import time
import uuid

HOST='7.248.102.65'
CID='deepep-tilexr-pr3'
LOCAL=Path('/run')/CID
IMAGE_INFO=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/images/deepep-pr3-green64-2ff3f36-cann921-20261212.json')


def occupancy():
    def card(i):
        smi=shutil.which('npu-smi') or '/usr/local/sbin/npu-smi'
        probe=subprocess.run([smi,'info','-t','proc-mem','-i',str(i)],
                             capture_output=True,text=True,timeout=12)
        idle=probe.returncode==0 and 'No process in device.' in probe.stdout
        busy=probe.returncode==0 and bool(re.search(r'Process id\s*:\s*\d+',probe.stdout))
        state='unknown' if idle==busy else ('idle' if idle else 'busy')
        return str(i),state
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        return dict(pool.map(card,range(8)))


def runtime():
    expected=json.loads(IMAGE_INFO.read_text())['image_id']
    cmd=['/usr/bin/runc','--root','/run/pr3-portable-state']
    state=subprocess.run(cmd+['state',CID],capture_output=True,text=True,timeout=15)
    if state.returncode==0:
        info=json.loads(state.stdout)
        spec=json.loads((Path(info['bundle'])/'config.json').read_text())
        assert info['status']=='running' and spec['annotations']['pr3.image']==expected
        assert spec['annotations']['pr3.host']==HOST
        return cmd+['exec',CID],expected
    info=json.loads(subprocess.check_output(['docker','container','inspect',CID],timeout=15))[0]
    assert info['State']['Running'] and info['Image']==expected
    assert info['Name']=='/'+CID
    assert info['Config']['Labels']['pr3.deployment'] in (CID,'pr3-2ff3f36-green-'+HOST.rsplit('.',1)[1])
    return ['docker','exec',CID],expected


def main():
    execute,image=runtime()
    (LOCAL/'out').mkdir(exist_ok=True)
    run_id='ep8-mte-'+uuid.uuid4().hex[:12]
    folder=LOCAL/'out'/run_id
    folder.mkdir()
    with ExitStack() as locks:
        for index in range(8):
            path=Path('/run/lock')/f'tilexr-npu-{index}.lock'
            lock=locks.enter_context(path.open('a+'))
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        before=occupancy()
        (folder/'occupancy-before.json').write_text(json.dumps(before))
        assert all(value=='idle' for value in before.values()),'NPU cards are busy or indeterminate'
        with socket.socket() as sock:
            sock.bind((HOST,0))
            port=sock.getsockname()[1]
        domain=120
        assert port+domain<65536
        with socket.socket() as sock:
            sock.bind((HOST,port+domain))
        command=['/opt/pr3/venv/bin/python3','/opt/pr3/DeepGEMM-Ascend/tests/test_mega_moe.py',
                 '--num-processes','8','--hidden','5120','--intermediate-hidden','2304',
                 '--num-experts','384','--num-topk','6','--num-shared-experts','1',
                 '--activation-clamp','10','--num-tokens','32','--routing','balanced',
                 '--low-latency','1','--combine-policy','mte','--comm-backend','tilexr',
                 '--tilexr-source','/opt/pr3/TileXR/source','--tilexr-install','/opt/pr3/TileXR/install',
                 '--tilexr-domain',str(domain),'--tilexr-rounds','3','--skip-prof','--skip-baseline',
                 '--clock-align','0','--align-mode','at-first','--op-mode','full',
                 '--samples-dir','/run/pr3-out/'+run_id+'/samples']
        import shlex
        shell='set -e; source /opt/pr3/runtime.env.sh; cd /opt/pr3; '+shlex.join(
            ['env','MASTER_ADDR='+HOST,'MASTER_PORT='+str(port),'WORLD_SIZE=1','RANK=0',
             'OMP_NUM_THREADS=1','DG_JIT_CACHE_DIR=/run/pr3-out/'+run_id+'/jit',*command])
        log=folder/'worker.log'
        started=time.time()
        with log.open('wb') as stream:
            child=subprocess.run(execute+['/usr/bin/timeout','-k','20s','900s',
                                         '/bin/bash','--noprofile','--norc','-c',shell],
                                 stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,timeout=950)
        after=occupancy()
        for _ in range(6):
            if all(value=='idle' for value in after.values()):
                break
            time.sleep(2)
            after=occupancy()
        report=dict(host=HOST,container=CID,image=image,run_dir=str(folder),log=str(log),
                    exit_code=child.returncode,occupancy_before=before,occupancy_after=after,
                    elapsed_seconds=round(time.time()-started,2),rounds=3,world_size=8)
        rows=[]
        if child.returncode==0:
            for rank in range(8):
                path=folder/'samples'/f'rank{rank:04d}_tilexr_dispatch.json'
                values=json.loads(path.read_text())
                assert len(values)==1
                row=values[0]
                assert row['rank']==rank and row['world_size']==8 and row['rounds']==3
                assert row['tokens_per_rank']==32 and row['op_mode']=='full'
                assert row['dispatch']=='tilexr-mte' and row['combine']=='mte'
                assert row['validation_control']=='tilexr-bootstrap' and not row['torch_process_group_initialized']
                assert row['cleanup_completed']
                assert all(row[key]=='PASS' for key in ('finite_output','repeated_output','expert_counts'))
                rows.append(dict(rank=rank,output_sha256=row['output_sha256']))
        report.update(status='PASS' if child.returncode==0 and all(v=='idle' for v in after.values()) else 'FAIL',
                      ranks_verified=len(rows),records=rows,npu_workloads_started=True)
        if child.returncode:
            diagnostics=[]
            for line in log.read_text(errors='replace').splitlines():
                if re.search(r'error:|Error:|Exception:|failed:|AssertionError|fatal error',line):
                    diagnostics.append(line.strip()[:500])
                if len(diagnostics)==4:
                    break
            report['diagnostics']=diagnostics
        (folder/'result.json').write_text(json.dumps(report,indent=2)+'\n')
        print(json.dumps(report),flush=True)
        if report['status']!='PASS':
            raise RuntimeError('EP8 failed; preserve worker.log and per-rank evidence before retry')


if __name__=='__main__':
    main()
