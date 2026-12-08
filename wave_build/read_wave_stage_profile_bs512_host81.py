"""Read profiling receipts and return bounded critical-core timing summaries."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import json,sys,types
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-wave-stageprofile-772ff7d-host81-bs512-v1')
p=root/'benchmark-receipt.json'
if not p.is_file():
 print(json.dumps(dict(read_only=True,device_launch=False,status='NO_BENCHMARK_RECEIPT',root_exists=root.exists())));raise SystemExit(0)
state=json.loads(p.read_text());active=state.get('active')
if active and isinstance(active.get('pid'),int):active['process_exists']=(Path('/proc')/str(active['pid'])).exists()
module=types.ModuleType('instrument_wave_profile');exec(INSTRUMENT,module.__dict__);sys.modules['instrument_wave_profile']=module
ns={};exec(ANALYZER,ns)
results=[]
for mode in ['direct','4x4','reduce8','pairfold']:
 files=sorted((root/'results'/mode).glob('rank-*/bs-512-wave-stage-profile.json'))
 row=dict(mode=mode,profile_files=len(files))
 if len(files)==16:
  row.update(ns['summarize']([json.loads(p.read_text()) for p in files]))
  plain=Path('/root/deepep-build-validation/ep16-wave-clockfix-772ff7d-host81-bs512-v1/results')/mode/'bs-512-rank-mean.json'
  row['production_slow_mean_us']=json.loads(plain.read_text())['slow_mean_us']
  measured=state.get('results',{}).get(mode)
  if measured:
   row['instrumented_slow_mean_us']=measured['slow_mean_us']
   row['elapsed_ratio_to_previous_production_run']=measured['slow_mean_us']/row['production_slow_mean_us']
 results.append(row)
for value in state.get('correctness',{}).values():value.pop('model_errors',None)
phase=state.get('phase');log=root/(str(phase)+'-benchmark.log');errors=[]
if log.is_file():errors=[s[:450] for s in log.read_text(errors='replace').splitlines() if any(t in s for t in ['error:','RuntimeError:','AssertionError:','ValueError:'])][:8]
report=dict(read_only=True,device_launch=False,test_reexecuted=False,status=state['status'],active=active,phase=phase,correctness=state.get('correctness'),profiles=results,first_errors=errors,accounting='All stage values are per-core medians. Child costs overlap parent costs. Sender and reducer work overlap. Clock instrumentation overhead is not assumed zero.')
(root/'stage-profile-summary.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,separators=(',',':')))
'''
code='INSTRUMENT='+repr((HERE/'instrument_wave_profile.py').read_text())+'\nANALYZER='+repr((HERE/'summarize_wave_profile.py').read_text())+'\n'+CODE
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,capture_output=True,text=True,timeout=120)
Path('stage-profile-bs512-summary.stdout.log').write_text(q.stdout);Path('stage-profile-bs512-summary.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Stage profiling analysis failed; inspect saved output without replaying device tests'
assert len(q.stdout.encode())<24000
print(q.stdout.strip())
