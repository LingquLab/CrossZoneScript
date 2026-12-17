"""编译固定版本，随后在 pod3 同一对空闲节点串行运行无预热的 16 次单包 kernel 启动。"""
import argparse
import contextlib
import io
import json
from pathlib import Path
import runpy
import sys
folder = Path(__file__).resolve().parent
sys.path.insert(0, str(folder))
from plan import BASE, REVISION
parser = argparse.ArgumentParser()
parser.add_argument('--args-file', type=Path, required=True)
request = parser.parse_args().args_file
args = json.loads(request.read_text(encoding='utf-8'))
assert args.get('execute') is True
prepared = Path(BASE) / 'prepared-v1.json'
if not prepared.exists():
    capture = io.StringIO()
    with contextlib.redirect_stdout(capture):
        runpy.run_path(str(folder / 'prepare_green.py'), run_name='__main__')
    (Path(BASE) / 'prepare-stdout.log').write_text(capture.getvalue(), encoding='utf-8')
record = json.loads(prepared.read_text(encoding='utf-8'))
assert record['revision'] == REVISION and len(record['plans']) == 1
assert all(p['idle_required_seconds'] == 5 and p['world'] == 16 for p in record['plans'])
sys.argv = [str(folder / 'run_suite_green.py'), '--args-file', str(request)]
runpy.run_path(str(folder / 'run_suite_green.py'), run_name='__main__')
