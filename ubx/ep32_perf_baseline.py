"""Measure the existing b776d5d performance binary; no build or other tests."""
import argparse
import json
import pathlib
import runpy
from ep32_run_bounded_phase import REVISION
from ssh_login import is_selected_green

parser = argparse.ArgumentParser()
parser.add_argument('--args-file',required=True)
args = json.loads(pathlib.Path(parser.parse_args().args_file).read_text())
assert args == {'bs':32}
if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
current = json.loads(pathlib.Path('ep32-rdma-clock-plan-'+REVISION[:12]+'.json').read_text())
plan = json.loads(pathlib.Path('ep32-rdma-clock-plan.json').read_text())
assert plan['revision'] == 'b776d5d27f4fd394860e0aa2c8a238d2ae2b8fbe'
assert plan['kernel_sha256'] == '625048bddb6521ff1cf91bfb7c183ee00cf03b6c9c24988dfc6b331587f5778d'
plan['cases']['32'] = {'port':current['cases']['128']['port'],
                       'label':'baseline-clock-full-bs32-control-01'}
prefix = 'ep32-baseline-b776d5d-control-bs'
runpy.run_path(str(pathlib.Path(__file__).with_name('ep32_rdma_clock_case.py')),
               init_globals={'PERFORMANCE_PLAN':plan,'PERFORMANCE_PREFIX':prefix},run_name='__main__')
