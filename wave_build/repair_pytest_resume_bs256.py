"""Repair a private dependency path, preserve failed import evidence, resume BS256."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
REPAIR=r'''
import datetime,json,os,shlex,subprocess,sys
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-five-bench-f2d2240-host79-bs256-v1')
p=root/'benchmark-receipt.json';state=json.loads(p.read_text())
assert state['status']=='FAIL' and not state.get('active') and not state['results']
run=state['runs']['baseline'];assert run['status']=='EXITED' and run['exit_code']==1
assert run['first_errors'] and all("No module named 'pytest'" in e for e in run['first_errors'])
env=dict(os.environ,TORCH_DEVICE_BACKEND_AUTOLOAD='0')
def command(args):
 return ['bash','--noprofile','--norc','-c','source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1\n'+shlex.join(args)]
donor=None
for py in ['/root/miniforge3/envs/py311_dsl/bin/python','/root/miniforge3/envs/py310_tpr/bin/python','/root/miniforge3/envs/py311_luya/bin/python']:
 if not Path(py).is_file():continue
 q=subprocess.run(command([py,'-c','import pytest,sysconfig;print(sysconfig.get_path("purelib"))']),capture_output=True,text=True,env=env,timeout=30)
 if q.returncode==0:donor=q.stdout.strip();break
assert donor, 'No installed pytest donor found; no benchmark replayed'
for version in ['baseline','wave']:
 py=state['runtimes'][version]['python']
 probe='import torch,torch_npu,deep_ep,json;print(json.dumps([torch.__file__,torch_npu.__file__,deep_ep.__file__]))'
 before=subprocess.check_output(command([py,'-c',probe]),env=env,text=True,timeout=60).strip()
 site=Path(subprocess.check_output(command([py,'-c','import sysconfig;print(sysconfig.get_path("purelib"))']),env=env,text=True).strip())
 dest=site/'pytest-donor-dependencies.pth';assert not dest.exists()
 dest.write_text(donor+'\n')
 after=subprocess.check_output(command([py,'-c',probe+';import pytest;assert not torch.npu.is_initialized()']),env=env,text=True,timeout=60).strip()
 assert before==after, 'Dependency repair changed the selected torch or deep_ep package'
stamp=str(__import__('time').time_ns());archive=root/('import-failure-'+stamp);archive.mkdir()
(archive/'benchmark-receipt.json').write_text(p.read_text())
for source in [root/'results/baseline',root/'baseline-benchmark.log']:
 if source.exists():source.rename(archive/source.name)
state.update(status='WAITING_FOR_IDLE',device_launch=False,runs={},phase='baseline')
state['dependency_repair']=dict(pytest_donor=donor,prior_evidence=str(archive),package_resolution_unchanged=True)
p.write_text(json.dumps(state,indent=2))
print(json.dumps(dict(status='REPAIRED',device_launch=False,prior_evidence=str(archive))))
'''
ssh=find_ssh('90.90.93.79')
q=subprocess.run([*ssh,'python3 -'],input=REPAIR,capture_output=True,text=True,timeout=240)
Path('bs256-pytest-repair.stdout.log').write_text(q.stdout)
Path('bs256-pytest-repair.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Dependency repair incomplete; inspect saved output without replay'
assert json.loads(q.stdout)['status']=='REPAIRED'
code='VERSIONS=["baseline"]\nROOT='+repr('/root/deepep-build-validation/ep16-five-bench-f2d2240-host79-bs256-v1')+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+(HERE/'remote_run_five_bench.py').read_text()
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=1200)
Path('bs256-baseline-resume.stdout.log').write_text(q.stdout)
Path('bs256-baseline-resume.stderr.log').write_text(q.stderr)
assert q.returncode==0,'BS256 baseline incomplete; inspect saved receipt and active state without replay'
d=json.loads(q.stdout)
for value in d.get('correctness',{}).values():value.pop('model_errors',None)
print(json.dumps(d,separators=(',',':')))
