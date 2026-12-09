"""Return compact stage vectors and save the full role medians/CSV on green."""
import csv,json,sys,types
from pathlib import Path
module=types.ModuleType('instrument_wave_p2_profile');exec(INSTRUMENT,module.__dict__);sys.modules['instrument_wave_p2_profile']=module
namespace={};exec(ANALYZER,namespace)
root=Path(ROOT)
state=json.loads((root/'benchmark-receipt.json').read_text())
profiles=[];full=[]
columns=None
for case in CASES:
 name=case['name']
 files=sorted((root/'results'/name).glob('rank-*/bs-256-wave-p2-stage-profile.json'))
 assert len(files)==16,'Missing or incomplete P2 stage ring files'
 result=namespace['summarize_profiles']([json.loads(p.read_text()) for p in files])
 assert columns in (None,result['columns'][:32]);columns=result['columns'][:32]
 plain=Path('/root/deepep-build-validation/ep16-wave-p2-first4-e95287b-host79-bs256-v1/results')/name/'bs-256-rank-mean.json'
 previous=json.loads(plain.read_text())['slow_mean_us']
 actual=state['results'][name]['slow_mean_us']
 result.update(case=name,production_slow_mean_us=previous,instrumented_slow_mean_us=actual,elapsed_ratio_to_previous_run=actual/previous)
 full.append(result)
 profiles.append(dict(case=name,plain_us=round(previous,3),instrumented_us=round(actual,3),ratio=round(actual/previous,3),roles={role:[round(v,2) if v else 0 for v in values[:32]] for role,values in result['roles'].items()}))
full_report=dict(revision=REV,bs=256,host='90.90.93.79',status=state['status'],profiles=full,accounting='Scalar-clock inclusive intervals. Async issue fields are not DMA/vector execution times. Concurrent cores and parent/child fields are not additive. Ratio is to a previous run, not an isolated overhead measurement.')
(root/'stage-profile-summary.json').write_text(json.dumps(full_report,indent=2))
with (root/'p2-bs256-stage-median-roles.csv').open('w',newline='') as f:
 writer=csv.writer(f);writer.writerow(['case','role',*full[0]['columns']])
 for item in full:
  for role,values in item['roles'].items():writer.writerow([item['case'],role,*values])
report=dict(status=state['status'],revision=REV,bs=256,host='90.90.93.79',baseline_reexecuted=False,ranks=16,retained_epochs=16,cores=56,columns=columns,profiles=profiles,accounting='Inclusive per-core medians; issue fields are submission intervals, not DMA/vector execution. Do not sum overlapping fields/cores. Ratio compares different runs.')
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096
print(text)
