"""核实就绪阶段未释放窗口后继续64p候选排队；只自动重试未启动NPU的资源拒绝。"""
import argparse
import ast
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import sys
import time

import run_native64_urma_dispatch as window
from run_queued64_full import BASE_SHA


PROBE=r'''
import json
from pathlib import Path
root=Path('/run/deepep-tilexr-pr3/out')/RUN_ID
cfg=json.loads((root/'config.json').read_text())
assert cfg['run_id']==RUN_ID and cfg['host']==HOST and cfg['dispatch_urma_write'] is True
assert cfg['writer_overlay']=='public-batch-cq-retired' and cfg['writer_overlay_sha256']==HEADER_SHA
result=dict(host=HOST,config_verified=True,worker_log_exists=(root/'worker.log').exists(),
 samples_directory_exists=(root/'samples').exists(),result_exists=(root/'result.json').exists(),failed=None)
p=root/'failed.json'
if p.is_file():result['failed']=json.loads(p.read_text()).get('error','')[:800]
if HOST.endswith('.57'):
 control=Path(CONTROL)
 result['release_exists']=(control/'release.json').exists()
 result['abort_exists']=(control/'abort.json').exists()
print(json.dumps(result),flush=True)
'''


def prove_no_launch(phase,ssh):
    from deploy_four_direct import remote_script
    active=json.loads((phase/'active-window.json').read_text(encoding='utf-8'))
    assert re.fullmatch(r'ep64-native-urma-dispatch-full-mte-A1-[0-9a-f]{10}',active['run_id'])
    assert active['backend']=='native' and active['batches']==[32] and active['timer_order']==[0]
    assert active['worker_sha256']=='caa02454cdec58cdabfa864d8814f8c10f1ac3beb502a03f5ad6f63db3af8ce6'
    hosts=['7.248.102.'+str(i) for i in range(57,65)];assert active['hosts']==hosts
    def read(host):
        values=dict(RUN_ID=active['run_id'],HOST=host,CONTROL=active['control'],
            HEADER_SHA='31863543864f747c79e88488ead5b8be50a3f48d7f7293f04012cf2f766ede6a')
        prefix=''.join(k+'='+repr(v)+'\n' for k,v in values.items())
        return ssh.run(host,remote_script(PROBE,prefix),'no-launch-'+phase.parent.name+'-'+host.rsplit('.',1)[1],timeout=45)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(read,hosts))
    assert all(n.get('config_verified') and not n['worker_log_exists'] and not n['samples_directory_exists'] and not n['result_exists'] for n in nodes), 'possible workload effects; stop admission retry'
    assert nodes[0]['release_exists'] is False and nodes[0]['abort_exists'] is True,'previous shared release boundary unclear'
    allowed=('NPU resources unavailable','prelaunch occupancy check failed','coordinator aborted preparation')
    assert all(n['failed'] and any(s in n['failed'] for s in allowed) for n in nodes),'not a pure resource admission rejection'
    return dict(run_id=active['run_id'],control=active['control'],npu_workloads_started=False,no_release_verified=True,nodes=nodes)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式JSON：queue_wait_seconds默认3600，上限3600；window_seconds默认600，上限900。固定先核对原生候选第3轮无release/无worker.log/无samples/仅资源拒绝；后续只有同样就绪拒绝可重排，真实工作负载失败立即停止；32p不操作。')
    args=p.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert set(config)<=set(('queue_wait_seconds','window_seconds'))
    wait=config.get('queue_wait_seconds',3600);seconds=config.get('window_seconds',600)
    assert type(wait) is int and 120<=wait<=3600 and type(seconds) is int and 600<=seconds<=900
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    import direct_ssh
    from session_ssh import HELPER
    hosts=['7.248.102.'+str(i) for i in range(57,65)];direct_ssh.PORTS.update({h:22 for h in hosts})
    evidence=[];status=output/'candidate-queue-state.json'
    def save(stage,**extra):status.write_text(json.dumps(dict(stage=stage,attempts=len(evidence),**extra),indent=2)+'\n',encoding='utf-8')
    with DirectSSH(output/'no-launch-evidence',HELPER) as ssh:
        previous=runs/'pr3-green64-native-urma-dispatch-small-20261213/3/execution/native-A1'
        evidence.append(prove_no_launch(previous,ssh))
        (output/'previous-admission-proof.json').write_text(json.dumps(evidence[-1],indent=2)+'\n',encoding='utf-8')
        deadline=time.monotonic()+wait
        attempt=0
        while attempt==0 or time.monotonic()<deadline-120:
            attempt+=1;remaining=max(120,int(deadline-time.monotonic()))
            folder=output/f'attempt{attempt:03d}';folder.mkdir()
            params=folder/'window-args.json'
            params.write_text(json.dumps(dict(queue_wait_seconds=remaining,window_seconds=seconds,writer_overlay='public-batch-cq-retired'))+'\n',encoding='utf-8')
            save('WAITING_OR_STARTING',attempt=attempt,window_directory=str(folder),remaining_idle_wait_seconds=remaining,npu_launch_confirmed=None)
            original=sys.argv
            try:
                sys.argv=[window.__file__,'--args-file',str(params)]
                window.main()
            except Exception as error:
                phase=folder/'native-A1'
                if not (phase/'active-window.json').is_file():
                    state=json.loads((folder/'native64-urma-state.json').read_text(encoding='utf-8'))
                    assert state['stage']=='STOPPED_WITHOUT_PASS' and state['active_window_exists'] is False
                    save('QUEUE_EXPIRED_WITHOUT_LAUNCH',npu_workloads_started=False)
                    raise
                try:proof=prove_no_launch(phase,ssh)
                except Exception as evidence_error:
                    save('STOPPED_WITH_UNVERIFIED_OR_WORKLOAD_EFFECTS',window_directory=str(folder),npu_launch_confirmed=None)
                    add_note=getattr(error,'add_note',None)
                    if callable(add_note):add_note('未满足仅资源拒绝的自动重排边界：'+str(evidence_error))
                    raise error from evidence_error
                evidence.append(proof)
                (output/'admission-rejections.json').write_text(json.dumps(evidence,indent=2)+'\n',encoding='utf-8')
                save('ADMISSION_REJECTED_REQUEUING',last_rejected=proof['run_id'],npu_workloads_started=False)
                continue
            finally:sys.argv=original
            summary=json.loads((folder/'native64-urma-summary.json').read_text(encoding='utf-8'))
            assert summary['status']=='PASS' and summary['all_nodes_cleanup_confirmed']
            (output/'queued-candidate-summary.json').write_text(json.dumps(summary,indent=2)+'\n',encoding='utf-8')
            save('WINDOW_PASS',control_dir=summary['control_dir'],npu_workloads_started=True)
            print(json.dumps(dict(status='PASS',purpose='Native64 candidate supported small window',
                dispatch=summary['dispatch'],combine=summary['combine'],bs=32,timer=0,clock=1,
                writer_overlay=summary['writer_overlay'],all_nodes_cleanup_confirmed=True,output_reference_match=summary['output_reference_match'],
                npu_workloads_started=True,paired_comparison_eligible=False,admission_rejections=len(evidence),control_dir=summary['control_dir'])),flush=True)
            return
    save('QUEUE_EXPIRED_WITHOUT_LAUNCH',npu_workloads_started=False)
    raise RuntimeError('64p resource queue expired without starting a new workload')


if __name__=='__main__':main()
