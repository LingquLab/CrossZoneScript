"""宿主机持有统一8卡锁，准备并验证仅增加rank窗口偏移的ABBA性能用例。"""
import argparse
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import subprocess as sp
import sys

from rank_offset_contract1217 import BATCH,CASE,BENCH_SHA,KERNEL_SHA,LOCK,check_evidence,patch_domain,sha
import node_impl1217 as impl

ROOT=Path('/home/cyj/combine32-compare')
RECIPE=ROOT/BATCH/'ep16/recipe'


def verify_shared_library():
    manifest=json.loads((ROOT/'pod3-migration1217/source-manifest.json').read_text())
    relative='combine32-compare/install/lib64/libtile-comm.so'
    expected=manifest['files'][relative]['sha256']
    assert sha(Path('/home/cyj')/relative)==expected,'SHARED_QP_LIBRARY_CHANGED'
    return expected


def try_lock():
    descriptor=os.open(LOCK,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o666)
    try:fcntl.flock(descriptor,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:os.close(descriptor);return None
    return descriptor


def prepare(node):
    verify_shared_library()
    plan_path=RECIPE/'benchmark-plan.json'
    if plan_path.is_file() and json.loads(plan_path.read_text()).get('rank_offset_bytes')==1024:
        impl.verify()
        return dict(stage='POD3_RANK_OFFSET_NODE_READY',node=node,rank_offset_bytes=1024,
            benchmark_sha256=BENCH_SHA,host_lock_path=LOCK,reused=True,new_npu_tests=0)
    result=impl.prepare(node)
    original=ROOT/'pushonly1217-tokenmajor/tests/megamoe_tilexr_dispatch.py'
    source_manifest=json.loads((ROOT/'pod3-migration1217/source-manifest.json').read_text())
    expected=source_manifest['files']['combine32-compare/pushonly1217-tokenmajor/tests/megamoe_tilexr_dispatch.py']['sha256']
    assert sha(original)==expected,'ORIGINAL_DISPATCH_HELPER_CHANGED'
    target=RECIPE/'rank_offset_dispatch.py'
    text=patch_domain(original.read_text())
    assert not target.exists() or target.read_text()==text
    target.write_text(text)
    launcher=RECIPE/'run-case.sh'
    before='python3 "$script_dir/abba_pushonly_bench.py"'
    contents=launcher.read_text();assert contents.count(before)==1
    contents=contents.replace(before,'python3 "$script_dir/rank_offset_entry1217.py"')
    assert sp.run(['bash','-n'],input=contents,capture_output=True,text=True).returncode==0
    launcher.write_text(contents)
    plan=json.loads(plan_path.read_text())
    plan.update(rank_offset_bytes=1024,host_lock_path=LOCK,comm_initializer='TileXRCommInitRankWithSharedQpDomain',
        memory_only_domain=False,underlying_allocation_unchanged=True,original_dispatch_helper_sha256=expected,
        experiment='ABBA layout comparison with rank*1024B logical peer window offset only')
    for name in ('run-case.sh','rank_offset_dispatch.py','rank_offset_contract1217.py','rank_offset_entry1217.py',
                 'rank_offset_host1217.py','node_impl1217.py'):
        plan['generated'][name]=sha(RECIPE/name)
    plan_path.write_text(json.dumps(plan,indent=2));impl.verify()
    return dict(result,stage='POD3_RANK_OFFSET_NODE_READY',rank_offset_bytes=1024,host_lock_path=LOCK,
        original_dispatch_helper_sha256=expected,patched_dispatch_helper_sha256=sha(target),new_npu_tests=0)


def validate_offset(config):
    assert config['phase']=='perf' and config['case']==CASE
    folder=ROOT/CASE/('node'+str(config['rank']))
    workspace_bytes=set()
    for rank in range(config['rank']*8,config['rank']*8+8):
        evidence=json.loads((folder/f'rank{rank:02d}-rank-offset.json').read_text())
        check_evidence(evidence,rank);workspace_bytes.add(evidence['workspace_bytes'])
        identity=json.loads((folder/f'rank{rank:02d}-abba-identity.json').read_text())
        assert identity['binary_before']['sha256']==identity['binary_after']['sha256']==KERNEL_SHA,'OFFSET_KERNEL_BINARY_CHANGED'
    assert len(workspace_bytes)==1
    return dict(rank_offset_rank_checks=8,rank_offset_bytes=1024,workspace_bytes=workspace_bytes.pop(),kernel_sha256=KERNEL_SHA)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--node',type=int,choices=range(57,65),required=True)
    parser.add_argument('--prepare',action='store_true');parser.add_argument('--idle',action='store_true')
    parser.add_argument('--preflight',action='store_true');parser.add_argument('--config-json');parser.add_argument('--verify-json')
    args=parser.parse_args();descriptor=None;original_run=sp.run
    try:
        if args.prepare:result=prepare(args.node)
        elif args.idle:
            descriptor=try_lock();available=descriptor is not None
            if available:os.close(descriptor);descriptor=None
            result=dict(node=args.node,occupancy=impl.occupancy(),host_lock_available=available)
        elif args.verify_json:
            config=json.loads(args.verify_json)
            result=dict(impl.run(config,existing=True),**validate_offset(config))
        else:
            descriptor=try_lock()
            if descriptor is None:
                result=dict(status='HOST_LOCK_BUSY',exit_code=3,node=args.node,host_lock_path=LOCK,processes_stopped=0)
                print(json.dumps(result),flush=True);return 3
            assert set(impl.occupancy().values())=={'idle'},'NPU_OCCUPIED_AFTER_HOST_LOCK'
            library_sha=verify_shared_library()
            # 运行时父进程继承锁fd；即使SSH包装进程退出，镜像运行期间仍持有统一锁。
            def inherited_run(*argv,**kwargs):
                kwargs['pass_fds']=tuple(set(kwargs.get('pass_fds',()))|{descriptor})
                return original_run(*argv,**kwargs)
            sp.run=inherited_run
            if args.preflight:result=impl.preflight(args.node)
            else:
                config=json.loads(args.config_json)
                assert args.node==config['nodes'][config['rank']] and config['nodes']==[58,59]
                result=impl.run(config)
                if result['exit_code']==0:result.update(validate_offset(config))
            assert verify_shared_library()==library_sha
            result.update(host_lock_path=LOCK,host_lock_held=True,processes_stopped=0,tilexr_library_sha256=library_sha)
        print(json.dumps(result,separators=(',',':')),flush=True)
        return result.get('exit_code',0)
    except Exception as error:
        print(json.dumps(dict(stage='POD3_RANK_OFFSET_NODE_ERROR',node=args.node,error=type(error).__name__,detail=str(error)[:300])),flush=True)
        return 1
    finally:
        sp.run=original_run
        if descriptor is not None:os.close(descriptor)


if __name__=='__main__':raise SystemExit(main())
