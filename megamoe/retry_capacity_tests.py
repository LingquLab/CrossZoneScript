#!/usr/bin/env python3
# 功能：核对容量适配部署，归档上次注册边界失败证据，继续既定64卡正确性与性能测试。
# 资源：只整理本任务证据；复用 HCCL 资格认证，等待设备空闲，不停止其他负载。
import argparse,json,time
from pathlib import Path
from pod_ops import Operations


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8-sig'))
    op=Operations(args);here=Path(__file__).resolve().parent
    deployed=json.loads((op.state/'capacity-deployment-result.json').read_text())
    assert deployed['status']=='PASS' and deployed['hosts']==8
    qualification=json.loads((op.state/'hccl-qualification-result.json').read_text())
    assert qualification['status']=='PASS' and qualification['environment_id']=='3d37d8d8f2bfb4ad5a6072d88acf094b64db63953c5845045177f76516108d78'
    marker=op.state/'capacity-retry-prepared.json'
    if not marker.exists():
        failed=json.loads((op.state/'full-correctness-summary.json').read_text())
        assert failed['status']=='FAIL' and failed['rank_records']==0 and failed['passed_ranks']==0
        assert failed['launch']['status']=='EXITED' and failed['launch']['exit_code']==1
        assert not (op.state/'full-performance-summary.json').exists()
        probe=(here/'container_idle_probe.py').read_text()
        code='''import hashlib,json,subprocess
from pathlib import Path
work=Path(REMOTE_ROOT);runtime=work/'runtime';name='megamoe-full64-979aa1f-a2'
metadata=json.loads((runtime/'workspace-capacity-deployment.json').read_text())
assert metadata['status']=='PASS' and metadata['source_patches']==DEPLOYED['source_patches']
assert hashlib.sha256((work/'output/install/lib64/libtile-comm.so').read_bytes()).hexdigest()==DEPLOYED['library_sha256']
extensions=list((work/'output/python/deep_gemm').glob('_C*.so'));assert len(extensions)==1
assert hashlib.sha256(extensions[0].read_bytes()).hexdigest()==DEPLOYED['extension_sha256']
container=json.loads(subprocess.check_output(['docker','inspect',name],text=True,timeout=10))[0]
assert container['State']['Running'] and container['Config']['Labels']['cross-zone-session']==SESSION
r=subprocess.run(['docker','exec',name,'python3','-c',PROBE],capture_output=True,text=True,timeout=15)
assert r.returncode==0 and json.loads(r.stdout)['idle'],'task processes remain; no test restart'
old_marker=runtime/'full-correctness-launch.json'
if old_marker.exists():
 failed=json.loads(old_marker.read_text());assert failed['status']=='EXITED' and failed['exit_code']==1
 text=(runtime/'full-correctness-launch.log').read_text(errors='replace')
 assert 'TileXR remote registration does not cover Dispatch workspace' in text
for name in ('full-correctness-launch.json','full-correctness-launch.log'):
 source=runtime/name;target=runtime/(name+'.pre-capacity')
 if source.exists():assert not target.exists();source.rename(target)
source=work/'output/correctness';target=work/'output/correctness.pre-capacity'
if source.exists():
 assert not list(source.glob('rank*_tilexr_dispatch.json'))
 assert not target.exists();source.rename(target)
assert not (work/'output/performance').exists()
print(json.dumps(dict(ready=True,source_patches=metadata['source_patches'],old_evidence_preserved=True)))
'''
        for key,value in [('REMOTE_ROOT',op.remote_root),('DEPLOYED',deployed),('SESSION',args['session_id']),('PROBE',probe)]:code=code.replace(key,repr(value))
        compile(code,'remote-prepare','exec')
        ready=op.call(code,timeout=35,label='capacity-retry-archive-all8');assert len(ready)==8
        archive=op.state/'pre-capacity';archive.mkdir(exist_ok=True)
        for name in ('full-correctness-summary.json','full-correctness-ranks.json','loader-compat-tests-result.json'):
            source=op.state/name;target=archive/name
            if source.exists():assert not target.exists();source.rename(target)
        marker.write_text(json.dumps(dict(source_patches=deployed['source_patches'],ready_hosts=8),indent=2))
    if args.get('wait_before_poll'):
        time.sleep(60)
    result=op.finish_tests()
    (op.state/'capacity-tests-result.json').write_text(json.dumps(result,indent=2))
    if result.get('stage')=='waiting-for-idle':
        devices=[device for host in result['occupancy'] for device in host['devices']]
        display=dict(stage='waiting-for-idle',next_phase=result['next_phase'],
            checked_at_utc=max(host['checked_at_utc'] for host in result['occupancy']),
            requested_devices=len(devices),idle_devices=sum(d['state']=='idle' for d in devices),
            busy_devices=sum(d['state']=='busy' for d in devices),
            owned_processes=sum(d.get('owned_processes',0) for d in devices),
            retry_after_seconds=60,npu_workload_started=False)
    else:display=result
    print(json.dumps(display))
    if result.get('status') in ('FAIL','BLOCKED','TIMED_OUT'):raise SystemExit(1)


if __name__=='__main__':main()
