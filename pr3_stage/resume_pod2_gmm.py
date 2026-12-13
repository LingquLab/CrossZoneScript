"""用户明确恢复pod2后核对上次排队未启动，恢复原E384纯GMM缺项；不触及64p。"""
import argparse
import json
from pathlib import Path
import sys

import run_queued32_gmm as queue


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式JSON：queue_wait_seconds默认600，120～3600。核对被取消第8轮仍无窗口/结果，再对65–68执行双占用探针、六次空闲、锁和Host复核。固定E384原纯GMM十项；成功后E192仍待独立布局/注册验收，不复用旧参考。')
    args=p.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert set(config)<=set(('queue_wait_seconds',))
    wait=config.get('queue_wait_seconds',600)
    assert type(wait) is int and 120<=wait<=3600
    previous=Path.cwd()/'runs/pr3-pod2-resumed-urma-stage-performance-20261213/8/execution'
    state=json.loads((previous/'queue32-state.json').read_text(encoding='utf-8'))
    assert state['stage']=='WAITING_FOR_IDLE' and state['npu_workloads_started'] is False and state['stable']<6
    assert not (previous/'no-dispatch-combine').exists()
    assert not (previous/'phase-status.json').exists() and not (previous/'stage-performance-summary.json').exists()
    output=args.args_file.resolve().parent
    proof=dict(previous_iteration=8,no_window_verified=True,npu_workloads_started=False,old_stage=state['stage'])
    (output/'cancelled8-no-launch-proof.json').write_text(json.dumps(proof,indent=2)+'\n',encoding='utf-8')
    params=output/'queue-args.json';params.write_text(json.dumps(dict(queue_wait_seconds=wait,preflight_only=False))+'\n',encoding='utf-8')
    original=sys.argv
    try:
        sys.argv=[queue.__file__,'--args-file',str(params)]
        queue.main()
    finally:sys.argv=original


if __name__=='__main__':main()
