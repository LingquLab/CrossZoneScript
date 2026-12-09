"""Read preserved calibration models and derive bounded exact residual/window diagnostics."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import json
from fractions import Fraction
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-wave-p3-clockdiag-f70dcf5-host81-bs256-v1')
s=json.loads((root/'benchmark-receipt.json').read_text());assert s['status']=='FAIL' and s.get('active') is None
files=sorted((root/'results/reduce8-mem-w32-o6').glob('rank-*/combine-clock-models.json'))
assert len(files)==16
saved=json.loads(files[0].read_text());models=saved['models'];assert len(models)==16
rows=[]
for rank in (0,1,7,8,9,10):
 m=models[rank];assert m['rank']==rank
 alpha=Fraction(m['alpha_num'],m['alpha_den'])
 bound=Fraction(m['alpha_error_num'],m['alpha_error_den'])
 windows=[];slopes=[];previous=None
 for w in m['windows']:
  dl=w['l']-m['l0'];offset=(w['r']-w['l'])-(m['r0']-m['l0'])
  value=Fraction(m['r0'])+alpha*dl+Fraction(1,2)
  residual=value.numerator//value.denominator-w['r']
  budget=Fraction(m['anchor_error_cycles'])+abs(dl)*bound+w['error_cycles']+1
  limit=-(-budget.numerator//budget.denominator)
  windows.append([w['window'],dl,offset,w['round_trip_cycles'],residual,limit])
  if previous:
   slopes.append(round(float(Fraction(w['r']-previous['r'],w['l']-previous['l'])-1)*1e6,6))
  previous=w
 rows.append(dict(rank=rank,rate_ppm=round(m['rate_ppm'],6),rate_bound_ppm=round(m['alpha_error_bound_ppm'],6),anchor_error_ns=m['anchor_error_cycles'],holdout=m['holdout_window'],heldout_residual_ns=m['residual_cycles'],heldout_limit_ns=m['holdout_limit_cycles'],valid=m['valid_samples'],rejected=m['rejected_samples'],windows=windows,adjacent_rate_ppm=slopes))
d=dict(read_only=True,device_launch=False,test_reexecuted=False,host='90.90.93.81',samples=saved['samples'],warmup=saved['warmup'],window_count=saved['windows'],gap_secs=saved['gap_secs'],columns=['window','local_delta_ns','offset_delta_ns','rtt_ns','fit_residual_ns','rtt_based_limit_ns'],ranks=rows)
text=json.dumps(d,separators=(',',':'));assert len(text.encode())<=4096
print(text)
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=120)
Path('p3-clock-windows.stdout.log').write_text(q.stdout);Path('p3-clock-windows.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Read preserved clock windows failed; do not replay test'
assert len(q.stdout.encode())<=4096
print(q.stdout.strip())
