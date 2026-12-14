"""在.188执行固定完整算子的BS512校时测试，保留内部详细trace和阶段失败证据。

入口只接受独立trial，不重启、不结束其他任务。源码由绿区获取后上传服务器编译。
"""
import argparse
import json
from pathlib import Path
import runpy

REVISION='43f6c399881e47d4593a2e35932a0daf88b1a56f'


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    supplied=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    args=dict(host='root@90.90.93.188',revision=REVISION,trial='trial4',urma_only=False,
              clock_sync=True,reboot_before_test=False,trace_first_round=True,
              require_local_sync=True,source_manifest="operator_local_sync_sources.json",
              directory='D:/ChenBohao/09-Tackle/01-BUX-disp-comb/result-trace/server188/operator-full-bs512-clock-sync-43f6c39-trial4')
    args.update(supplied)
    assert args['host']=='root@90.90.93.188' and args['revision']==REVISION
    assert args['trace_first_round'] is True and args['require_local_sync'] is True
    assert args['source_manifest']=='operator_local_sync_sources.json'
    assert args['clock_sync'] is True and args['urma_only'] is False and args['reboot_before_test'] is False
    folder=Path(__file__).resolve().parent
    invoke=runpy.run_path(str(folder/'operator_full_build_measure.py'))['invoke']
    invoke(folder/'operator_full_trial.py',args,'server188-clock-'+args['trial']+'.args.json')


if __name__=='__main__':
    main()
