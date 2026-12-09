import subprocess
from transport import find_ssh
REMOTE=r'''
import collections,csv,json,pathlib
base=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
r={'read_only':True,'profiles':[]}
for label,root in [('failed',base/'fixed-compare-v2/baseline-bs128-m512-fixed-v2'),('prior_pass',base/'baseline-bs128-m512-v1')]:
 files=list(root.glob('output/*/case_00000/normal/clock_graph/dispatch/rank_005/replay_00/**/kernel_details.csv'))
 for p in files[:2]:
  with p.open(encoding='utf-8-sig',newline='') as f:
   reader=csv.DictReader(f);fields=reader.fieldnames;rows=list(reader)
  names=collections.Counter(row.get('Name',row.get('Op Name','')) for row in rows)
  r['profiles'].append({'label':label,'header':fields,'rows':len(rows),'names':names.most_common(10),'examples':rows[:2]})
p=base/'baseline-source/tests/elastic/test_ep_low_latency.py';lines=p.read_text().splitlines()
i=next(i for i,l in enumerate(lines) if l.startswith('def profiler_kernel_records('))
r['parser']=lines[i:i+43]
print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,text=True,capture_output=True,timeout=60)
if p.returncode:raise RuntimeError(p.stderr[-400:])
print(p.stdout.strip())
