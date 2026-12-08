"""Read the failed private repair's saved traceback and available pytest donors."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
base=Path(r'D:\code-project\harness\plugins\cross-zone-development\.state\b563aca5-0ce4-4be7-b332-a335815c49c0\runs\ep16-baseline-bs256-pytest-repair-resume\1\execution')
files=list(base.rglob('bs256-pytest-repair.stderr.log')) if base.is_dir() else []
assert len(files)<=1
saved=files[0].read_text(errors='replace').splitlines() if files else []
errors=[x[:500] for x in saved if any(t in x for t in ['Error:', 'AssertionError:', 'raise ', 'assert ', 'ModuleNotFoundError:', 'ImportError:'])][-12:]
CODE=r'''
from pathlib import Path
import json
root=Path('/root/deepep-build-validation/ep16-five-bench-f2d2240-host79-bs256-v1')
rows=[]
for parent in ['/root/miniforge3/envs','/root/anaconda3/envs','/root/miniconda3/envs']:
 p=Path(parent)
 for init in list(p.glob('*/lib/python*/site-packages/_pytest/__init__.py'))[:30]:
  rows.append(dict(site=str(init.parents[1]),pytest_exists=(init.parents[1]/'pytest/__init__.py').is_file()))
repairs=[]
for version in ['wave','baseline']:
 p=root/(version+'-runtime/lib/python3.11/site-packages/pytest-donor-dependencies.pth')
 repairs.append(dict(version=version,exists=p.is_file(),donor=p.read_text().strip() if p.is_file() else None))
d=json.loads((root/'benchmark-receipt.json').read_text())
print(json.dumps(dict(read_only=True,device_launch=False,available_pytest=rows,repairs=repairs,benchmark_status=d['status'],active=d.get('active')),separators=(',',':')))
'''
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
assert q.returncode==0,'Dependency diagnostic query failed'
print(json.dumps(dict(read_only=True,device_launch=False,saved_log_found=bool(files),saved_errors=errors,remote=json.loads(q.stdout)),separators=(',',':')))
