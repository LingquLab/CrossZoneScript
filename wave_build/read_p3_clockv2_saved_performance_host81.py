"""Bounded read-only analysis of the completed P3 clock-v2 BS256 runs."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import csv,json,math,statistics
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-wave-p3-clockv2-first4-b9eaad1-host81-bs256-v1')
receipt=json.loads((root/'benchmark-receipt.json').read_text())
assert receipt['status']=='PASS' and receipt.get('active') is None and len(receipt['results'])==4
rows=[]
def rounded(value):return round(value,3)
for case in receipt['requested_cases']:
 name=case['name'];out=root/'results'/name
 files=list(out.glob('bs-*-rank-mean.json'));assert len(files)==1
 report=json.loads(files[0].read_text());samples=report['samples_by_rank'];assert len(samples)==16
 means=[statistics.mean(s[-50:]) for s in samples];slow=max(range(16),key=lambda i:means[i])
 row=dict(case=name,rank_mean_us=[rounded(x) for x in means],slow_rank=slow,slow_first5_us=rounded(statistics.mean(samples[slow][:5])),slow_last5_us=rounded(statistics.mean(samples[slow][-5:])))
 kernels=[]
 for rank in dict.fromkeys([0,slow]):
  rankdir=out/('rank-'+str(rank));csvs=list(rankdir.rglob('*kernel_details*.csv')) or list(rankdir.rglob('*op_summary*.csv'))
  assert csvs,'Missing official kernel profile'
  groups={}
  with csvs[0].open(encoding='utf-8-sig',newline='') as f:
   reader=csv.DictReader(f);fields=reader.fieldnames
   nk=next(k for k in ['Name','Op Name','OP Name','Task Name'] if k in fields)
   dk=next(k for k in ['Duration(us)','Duration (us)','Task Duration(us)'] if k in fields)
   for r in reader:
    if r[nk] not in ('ep16_wave','clock_wait_table'):continue
    value=float(r[dk].replace(',',''));assert math.isfinite(value)
    groups.setdefault(r[nk],[]).append(value)
  for kernel,values in groups.items():
   kernels.append(dict(rank=rank,kernel=kernel,count=len(values),mean_us=rounded(statistics.mean(values)),median_us=rounded(statistics.median(values)),min_us=rounded(min(values)),max_us=rounded(max(values))))
 row['kernels']=kernels
 budgets=list(out.glob('rank-*/combine-clock-deadline-budgets.json'))
 row['clock_budget_ns']=dict(ranks=len(budgets),max_total=max((json.loads(p.read_text())['max_total_ns'] for p in budgets),default=None))
 model_files=list(out.glob('rank-*/combine-clock-models.json'))
 if model_files:
  d=json.loads(model_files[0].read_text());models=d['models']
  row['clock']=dict(samples=d['samples'],warmup=d['warmup'],windows=d['windows'],gap_secs=d['gap_secs'],all_residual_validated=all(m['residual_validated'] for m in models),max_rate_bound_ppm=rounded(max(m['alpha_error_bound_ppm'] for m in models)),max_abs_residual_ns=max(abs(m.get('residual_cycles') or 0) for m in models))
 rows.append(row)
result=dict(read_only=True,device_launch=False,test_reexecuted=False,host='90.90.93.81',bs=256,revision=receipt['runtimes']['wave']['revision'],cases=rows,note='Official ep16_wave kernel duration excludes the clock_wait_table kernel')
(root/'saved-performance-diagnostic.json').write_text(json.dumps(result,indent=2))
text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096
print(text)
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=180)
Path('p3-clockv2-saved-perf.stdout.log').write_text(q.stdout);Path('p3-clockv2-saved-perf.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Saved performance diagnostic failed; inspect saved logs without replaying tests'
assert len(q.stdout.encode())<=4096
print(q.stdout.strip())
