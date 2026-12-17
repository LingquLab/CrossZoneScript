"""先准备有兼容容器的跨 pod 用例，再在连续空闲 5 秒后运行；缺失拓扑单独保留。"""
import argparse
import contextlib
import io
import json
from pathlib import Path
import runpy
import sys
folder=Path(__file__).resolve().parent
sys.path.insert(0,str(folder))
from plan import BASE, REVISION
parser=argparse.ArgumentParser()
parser.add_argument('--args-file',type=Path,required=True)
request=parser.parse_args().args_file
args=json.loads(request.read_text(encoding='utf-8'))
assert args.get('execute') is True
checkpoint=Path(BASE)/'suite-crosspod16-v1/state.json'
prepared=Path(BASE)/'prepared-v1.json'
if not checkpoint.exists():
    capture=io.StringIO()
    try:
        with contextlib.redirect_stdout(capture):
            runpy.run_path(str(folder/'discover_prepare_green.py'),run_name='__main__')
    finally:
        Path(BASE).mkdir(parents=True,exist_ok=True)
        (Path(BASE)/'prepare-run-stdout.log').write_text(capture.getvalue(),encoding='utf-8')
record=json.loads(prepared.read_text(encoding='utf-8'))
assert record['revision']==REVISION and record['plans']
assert all(p['world']==16 and p['idle_required_seconds']==5 for p in record['plans'])
sys.argv=[str(folder/'run_suite_green.py'),'--args-file',str(request)]
runpy.run_path(str(folder/'run_suite_green.py'),run_name='__main__')
