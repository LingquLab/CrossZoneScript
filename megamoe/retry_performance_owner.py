#!/usr/bin/env python3
# 功能：保留64卡正确性结果，归档 RA 重复初始化失败的性能采集，再以 HCCL owner 顺序采集。
# 资源：只改本任务脚本与证据目录；复用既有 HCCL 认证，全部设备空闲才运行。
import argparse,json,time
from pathlib import Path
from pod_ops import Operations


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8-sig'))
    op=Operations(args);here=Path(__file__).resolve().parent
    correct=json.loads((op.state/'full-correctness-summary.json').read_text())
    assert correct['status']=='PASS' and correct['passed_ranks']==64 and correct['all_ranks_present']
    deployed=json.loads((op.state/'capacity-deployment-result.json').read_text());assert deployed['status']=='PASS' and deployed['hosts']==8
    marker=op.state/'performance-owner-retry-prepared.json'
    if not marker.exists():
        failed=json.loads((op.state/'full-performance-summary.json').read_text())
        assert failed['status']=='FAIL' and failed['launch']['status']=='EXITED' and failed['launch']['exit_code']==1
        probe=(here/'container_idle_probe.py').read_text()
        code='''import hashlib,json,shutil,subprocess
from pathlib import Path
work=Path(REMOTE_ROOT);runtime=work/'runtime';name='megamoe-full64-979aa1f-a2'
metadata=json.loads((runtime/'workspace-capacity-deployment.json').read_text())
assert metadata['source_patches']==DEPLOYED['source_patches']
assert hashlib.sha256((work/'output/install/lib64/libtile-comm.so').read_bytes()).hexdigest()==DEPLOYED['library_sha256']
container=json.loads(subprocess.check_output(['docker','inspect',name],text=True,timeout=10))[0]
assert container['State']['Running'] and container['Config']['Labels']['cross-zone-session']==SESSION
r=subprocess.run(['docker','exec',name,'python3','-c',PROBE],capture_output=True,text=True,timeout=15)
assert r.returncode==0 and json.loads(r.stdout)['idle'],'surviving test processes; no restart'
old=runtime/'full-performance-launch.json'
if old.exists():
 failed=json.loads(old.read_text());assert failed['status']=='EXITED' and failed['exit_code']==1
 text=(runtime/'full-performance-launch.log').read_text(errors='replace')
 assert 'hcclCommInitRootInfoConfig' in text and 'error code is 19' in text
for name in ('full-performance-launch.json','full-performance-launch.log'):
 source=runtime/name;target=runtime/(name+'.pre-hccl-owner')
 if source.exists():assert not target.exists();source.rename(target)
source=work/'output/performance';target=work/'output/performance.pre-hccl-owner'
if source.exists():
 assert not list(source.glob('rank*/capture.json')),'capture metadata exists; inspect before repeating'
 assert not target.exists();source.rename(target)
source=runtime/'profile_full64.py';target=runtime/'profile_full64.py.pre-hccl-owner'
if not target.exists():shutil.copyfile(source,target)
print(json.dumps(dict(ready=True,correctness_preserved=True,old_performance_evidence_preserved=True)))
'''
        for key,value in [('REMOTE_ROOT',op.remote_root),('DEPLOYED',deployed),('SESSION',args['session_id']),('PROBE',probe)]:code=code.replace(key,repr(value))
        compile(code,'remote-owner-prepare','exec')
        ready=op.call(code,timeout=35,label='performance-owner-archive-all8');assert len(ready)==8
        archive=op.state/'pre-hccl-owner';archive.mkdir(exist_ok=True)
        for name in ('full-performance-summary.json','capacity-tests-result.json'):
            source=op.state/name;target=archive/name
            if source.exists():assert not target.exists();source.rename(target)
        marker.write_text(json.dumps(dict(correctness_passed_ranks=64,source_patches=deployed['source_patches']),indent=2))
    if args.get('wait_before_poll'):time.sleep(60)
    result=op.finish_tests()
    (op.state/'performance-owner-tests-result.json').write_text(json.dumps(result,indent=2))
    if result.get('stage')=='waiting-for-idle':
        devices=[d for host in result['occupancy'] for d in host['devices']]
        display=dict(stage='waiting-for-idle',next_phase=result['next_phase'],
            checked_at_utc=max(host['checked_at_utc'] for host in result['occupancy']),
            requested_devices=len(devices),idle_devices=sum(d['state']=='idle' for d in devices),
            busy_devices=sum(d['state']=='busy' for d in devices),retry_after_seconds=60,npu_workload_started=False)
    else:display=result
    print(json.dumps(display))
    if result.get('status') in ('FAIL','BLOCKED','TIMED_OUT'):raise SystemExit(1)


if __name__=='__main__':main()
