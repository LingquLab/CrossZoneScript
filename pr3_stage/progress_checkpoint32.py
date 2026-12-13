"""有界读取本会话32p任务进度，终态或8分钟检查点返回，供蓝侧定期汇报。"""
import argparse
import datetime
import json
from pathlib import Path
import time

TARGETS={'e384-combine-diagnostic':('pr3-pod2-e384-combine-timer-diagnostic-20261214','e384-combine-diagnostic-summary.json','e384-combine-diagnostic-state.json'),
    'e384-remaining-case':('pr3-pod2-e384-remaining-cases-20261214','e384-case-summary.json','e384-case-state.json')}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式JSON：target=e384-combine-diagnostic或e384-remaining-case；target_iteration必填；observe_seconds默认480、60～480。只读本会话本任务状态，终态或8分钟返回一个检查点，不访问服务器、不启动NPU、不输出原始日志。')
    args=p.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert set(config)<= {'target','target_iteration','observe_seconds'}
    task,summary_name,state_name=TARGETS[config['target']];iteration=config['target_iteration'];seconds=config.get('observe_seconds',480)
    assert type(iteration) is int and iteration>0 and type(seconds) is int and 60<=seconds<=480
    output=args.args_file.resolve().parent;target=Path.cwd()/'runs'/task/str(iteration)/'execution';deadline=time.monotonic()+seconds
    state=None;terminal=None
    while True:
        for name in (state_name,summary_name):
            path=target/name
            if path.is_file() and path.stat().st_size<4*1024*1024:
                try:
                    value=json.loads(path.read_text(encoding='utf-8'))
                    if name==state_name:state={k:value[k] for k in ('stage','workload_status','num_experts','batches','timers') if k in value}
                    else:terminal={k:value[k] for k in ('status','purpose','workload_status','formal_performance_eligible') if k in value}
                except (ValueError,OSError):pass
        if terminal is not None or time.monotonic()>=deadline:break
        time.sleep(min(15,max(0,deadline-time.monotonic())))
    report=dict(status='PASS',purpose='read-only progress checkpoint; not workload PASS',npu_workloads_started=False,
        target_task=task,target_iteration=iteration,observed_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        terminal_summary_found=terminal is not None,terminal=terminal,state=state,
        next_action='蓝侧据此向用户汇报；若主任务未终态且仍获授权，继续下一个有界检查点，不重复主任务')
    (output/'progress-checkpoint.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
