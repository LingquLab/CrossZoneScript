"""在 Pod3 按阶段依次运行原生与 TileXR 的 64p 性能配对。"""

import argparse
import contextlib
import json
from pathlib import Path
import time

from run_queued64_full import BATCHES, STAGES, main as run_window


def save(path, data):
    pending=path.with_suffix('.tmp')
    pending.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    pending.replace(path)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help=(
        '显式 JSON。modes 和 stop_at_epoch 必填，transport 默认 mte，batches 默认六个 BS，'
        'queue_wait_seconds 默认 120，window_seconds 默认 600。每个模式依次原生 A1、TileXR B1。'
        '任一执行或验收失败时保留进度并退出。截止前时间不足时在窗口边界结束。'))
    args=parser.parse_args()
    config=json.loads(args.args_file.read_text(encoding='utf-8'))
    modes=config['modes']
    transport=config.get('transport','mte')
    assert isinstance(modes,list) and modes and len(set(modes))==len(modes)
    assert all(mode in STAGES for mode in modes)
    assert transport in ('mte','urma6','urma6p2')
    assert transport=='mte' or all('combine' in STAGES[mode] for mode in modes)
    cutoff=config['stop_at_epoch']
    wait=config.get('queue_wait_seconds',120)
    seconds=config.get('window_seconds',600)
    assert type(cutoff) is int and type(wait) is int and 120<=wait<=14400
    assert type(seconds) is int and 600<=seconds<=1800
    output=args.args_file.resolve().parent
    checkpoint=output/'stage-pair-progress.json'
    progress=dict(status='PREPARING',transport=transport,requested_modes=modes,completed=[],active=None)
    save(checkpoint,progress)
    for mode in modes:
        if time.time()+2*(wait+seconds+390)>=cutoff:
            progress['status']='CUTOFF'
            break
        reference=None
        for backend,trial in [('native','A1'),('tilexr','B1')]:
            folder=output/mode/trial
            folder.mkdir(parents=True)
            window_args=folder/'args.json'
            save(window_args,dict(backend=backend,trial=trial,op_mode=mode,transport=transport,
                batches=config.get('batches',BATCHES),queue_wait_seconds=wait,window_seconds=seconds,
                stop_at_epoch=cutoff,require_runc=True))
            progress.update(status='RUNNING',active=dict(op_mode=mode,backend=backend,trial=trial))
            save(checkpoint,progress)
            try:
                with (folder/'runner.log').open('w',encoding='utf-8') as stream,contextlib.redirect_stdout(stream):
                    run_window(['--args-file',str(window_args)],reference_summary=reference)
            except Exception as error:
                progress.update(status='FAILED',error_type=type(error).__name__)
                save(checkpoint,progress)
                raise
            summary=json.loads((folder/'queued64-full-summary.json').read_text(encoding='utf-8'))
            if backend=='native':
                reference=summary
        progress['completed'].append(dict(op_mode=mode,timer_cases=summary['timer_cases'],
            all_nodes_cleanup_confirmed=summary['all_nodes_cleanup_confirmed'],reference_a1_match=summary['reference_a1_match']))
        progress['active']=None
        save(checkpoint,progress)
    else:
        progress['status']='PASS'
    save(checkpoint,progress)
    print(json.dumps(progress),flush=True)


if __name__=='__main__':
    main()
