"""暂停本次 TileXR reduce 的性能采样；保留正确性诊断和既有结果。"""
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import sys

import node_pause_large as scoped

ROOT=Path('/home/cyj/combine32-compare')
SCOPE=ROOT/'tilexr1216'
CASE=re.compile(r'(pr3|sentinel)-32p-bs256-tilexr1216-r[1-3]-perf-mte')


def matches(args,coordinator):
    if coordinator:
        return str(SCOPE/'recipe/tilexr1216_warm_controller.py') in args
    if not any(str(ROOT) in arg for arg in args):return False
    return any(CASE.search(arg) for arg in args)


def main(coordinator=False):
    SCOPE.mkdir(parents=True,exist_ok=True)
    marker=SCOPE/'PERFORMANCE.PAUSED'
    if not marker.exists():
        marker.write_text('User paused performance sampling; diagnose current Sentinel correctness only.\n')
    snapshot=scoped.processes()
    roots={pid for pid,row in snapshot.items() if pid!=os.getpid() and matches(row['args'],coordinator)}
    selected=set(roots)
    while True:
        children={pid for pid,row in snapshot.items() if row['ppid'] in selected}
        if children<=selected:break
        selected|=children
    assert os.getpid() not in selected
    stages=set()
    for pid in selected:
        try:
            root=(Path('/proc')/str(pid)/'root').resolve(strict=True)
            if root.name=='rootfs' and root.parent.parent==Path('/home/cyj/verified32-sentinel') and root.parent.name.startswith('.image-run.'):
                stages.add(root.parent)
        except OSError:pass
    assert not scoped.terminate(snapshot,selected),'SCOPED_PERFORMANCE_PROCESSES_REMAIN'
    cleanup=[]
    if stages:
        sys.path.insert(0,str(ROOT/'recipe'))
        import cleanup_image
        for stage in sorted(stages):
            result=cleanup_image.cleanup(stage)
            assert result['after']==0,'PERFORMANCE_TASK_MOUNTS_REMAIN'
            cleanup.append(dict(stage=str(stage),mounts_after=0))
    assert not any(matches(row['args'],coordinator) for pid,row in scoped.processes().items() if pid!=os.getpid())
    progress=SCOPE/'reports/warm-run01/progress.json'
    completed=json.loads(progress.read_text()) if progress.exists() else []
    return dict(stage='SENTINEL_PERFORMANCE_PAUSED',coordinator=coordinator,
        checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),task_processes=0,
        terminated=len(selected),cleanup=cleanup,marker=str(marker),
        performance_cases=sum(row['phase']=='perf' for row in completed),
        profiling_cases=sum(row['phase']=='profile' for row in completed))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--coordinator',action='store_true')
    args=parser.parse_args()
    try:print(json.dumps(main(args.coordinator)),flush=True)
    except Exception as error:
        print(json.dumps(dict(stage='SENTINEL_PERFORMANCE_PAUSE_FAILED',error=type(error).__name__,detail=str(error)[:250])),file=sys.stderr)
        raise SystemExit(1)
