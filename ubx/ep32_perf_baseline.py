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
assert args.get('bs') == 32 and set(args) <= {'bs','attempt','recover'}
attempt = args.get('attempt',1)
assert type(attempt) is int and attempt in (1,2)
recover = args.get('recover',False)
assert type(recover) is bool
if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
current = json.loads(pathlib.Path('ep32-rdma-clock-plan-'+REVISION[:12]+'.json').read_text())
plan = json.loads(pathlib.Path('ep32-rdma-clock-plan.json').read_text())
assert plan['revision'] == 'b776d5d27f4fd394860e0aa2c8a238d2ae2b8fbe'
assert plan['kernel_sha256'] == '625048bddb6521ff1cf91bfb7c183ee00cf03b6c9c24988dfc6b331587f5778d'
plan['cases']['32'] = {'port':current['cases']['128']['port'],
                       'label':'baseline-clock-full-bs32-control-'+format(attempt,'02d')}
prefix = 'ep32-baseline-b776d5d-control'+('-02' if attempt == 2 else '')+('-recovered' if recover else '')+'-bs'
runpy.run_path(str(pathlib.Path(__file__).with_name('ep32_rdma_clock_case.py')),
               init_globals={'PERFORMANCE_PLAN':plan,'PERFORMANCE_PREFIX':prefix},run_name='__main__')
