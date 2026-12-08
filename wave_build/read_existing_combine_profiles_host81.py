"""Summarize existing official profiler CSVs; no device execution."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import collections,csv,json,math,statistics
from pathlib import Path
parent=Path('/root/deepep-build-validation')
rows=[]
for bs in [128,512]:
 for mode in ['baseline','direct','4x4','reduce8','pairfold']:
  if bs==128 and mode=='baseline':root=parent/'ep16-five-bench-f2d2240-host81-bs128-v1/results/baseline'
  else:root=parent/('ep16-wave-clockfix-772ff7d-host81-bs'+str(bs)+'-v1')/'results'/mode
  cases=list(root.glob('bs-*-rank-mean.json'));assert len(cases)==1
  report=json.loads(cases[0].read_text());samples=report.get('samples_by_rank')
  slow=None
  if isinstance(samples,list) and samples and all(isinstance(v,list) and v for v in samples):slow=max(range(len(samples)),key=lambda r:statistics.mean(samples[r]))
  csvs=list(root.rglob('*.csv'));selected=[]
  for rank in dict.fromkeys([0,slow] if slow is not None else [0]):
   files=[p for p in csvs if ('rank-'+str(rank)) in p.relative_to(root).parts and ('kernel_details' in p.name or 'op_summary' in p.name)]
   # kernel_details and op_summary can export the same device events twice.
   preferred=[p for p in files if 'kernel_details' in p.name]
   files=(preferred or files)[:1]
   groups=collections.defaultdict(list);schemas=[]
   for file in files[:4]:
    with file.open(newline='',encoding='utf-8-sig') as stream:
     reader=csv.DictReader(stream);fields=reader.fieldnames or [];schemas.append(dict(file=str(file.relative_to(root)),columns=fields[:24]))
     name=next((k for k in ['Name','Op Name','OP Name','Task Name'] if k in fields),None)
     duration=next((k for k in ['Duration(us)','Duration (us)','Task Duration(us)'] if k in fields),None)
     if not name or not duration:continue
     for row in reader:
      try:value=float(row[duration].replace(',',''))
      except (ValueError,TypeError):continue
      if math.isfinite(value):groups[row[name]].append(value)
   kernels=[]
   for name,values in groups.items():
    values.sort();kernels.append(dict(name=name[:160],count=len(values),mean_us=round(statistics.mean(values),4),p50_us=round(statistics.median(values),4),p99_us=round(values[min(len(values)-1,math.ceil(.99*len(values))-1)],4),min_us=values[0],max_us=values[-1]))
   selected.append(dict(rank=rank,csv_files=len(files),schemas=schemas[:1],kernels=sorted(kernels,key=lambda x:x['mean_us']*x['count'],reverse=True)[:6]))
  rows.append(dict(bs=bs,mode=mode,slow_mean_us=report['slow_mean_us'],csv_files=len(csvs),slow_rank=slow,rank_profiles=selected))
result=dict(read_only=True,device_launch=False,test_reexecuted=False,host='90.90.93.81',scope='existing_kernel_level_profiles',cases=rows,note='Clock-wait kernel is intentional launch alignment, not Combine execution time')
print(json.dumps(result,separators=(',',':')))
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=180)
Path('existing-combine-profiles.stdout.log').write_text(q.stdout);Path('existing-combine-profiles.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Existing profiler analysis failed; inspect saved query output without replaying tests'
d=json.loads(q.stdout);text=json.dumps(d,separators=(',',':'))
while len(text.encode())>24000:
 removed=False
 for case in d['cases']:
  for rank in case['rank_profiles']:
   if rank['schemas']:rank['schemas']=[];removed=True
 if not removed:break
 text=json.dumps(d,separators=(',',':'))
assert len(text.encode())<24000
print(text)
