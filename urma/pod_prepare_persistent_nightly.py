"""在八节点持久目录构建和分发完整源码、SDK和320项产物；不启动测试或计划任务。"""
import argparse
import json
import os
from pathlib import Path

from nightly import cache_settings
import pod_prepare_dispatch_nightly

ROOT='/opt/tilexr-comm-nightly-86d5'


def main(args):
    state=Path.cwd()/'persistent-nightly320-state';state.mkdir(exist_ok=True)
    options=dict(args,runtime='host',sdk_revision=None,root_prefix=ROOT+'/suites/',full_source=True,register_scheduler=False)
    options.update(cache_settings(state))
    previous=Path.cwd();os.chdir(state)
    try:return pod_prepare_dispatch_nightly.main(options)
    finally:os.chdir(previous)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
