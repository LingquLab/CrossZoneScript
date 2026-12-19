"""Analyze already saved samples and classify the failed trace validation."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import combine_ep16_correctness as runner

data=json.loads(Path('combine-6364-performance-summary.json').read_text(encoding='utf-8'))
profiles=[item for node in data['profile'] for item in node['profiles']]
assert data['status']=='PASS' and sorted(item['rank'] for item in profiles)==list(range(16))
leaders=Counter()
for i in range(50):
    maximum=max(item['samples_us'][i] for item in profiles)
    for item in profiles:
        if item['samples_us'][i]==maximum:
            leaders[item['rank']]+=1
CODE=r'''from pathlib import Path
from collections import Counter
import json,re
root=Path('/home/cyj/combine-6364-stage-profile-b80ae775f99b/profile/ranks')
failures=Counter()
ranks=[]
for path in root.glob('node*/rank_*.log'):
    for line in path.read_text(errors='replace').splitlines():
        match=re.match(r'POOLED_COMBINE_FAIL rank=(\d+): (.*)',line)
        if match:
            ranks.append(int(match[1]));failures[match[2][:180]]+=1
print('CZD_TRACE_FAILURE_CLASS '+json.dumps({'host':host,'failed_ranks':ranks,'reasons':dict(failures),'read_only':True}))
'''
def read(host):
    return runner.remote_program(host,'host='+repr(host)+'\n'+CODE,'CZD_TRACE_FAILURE_CLASS ',40)
with ThreadPoolExecutor(max_workers=2) as pool:
    failures=list(pool.map(read,['7.248.102.63','7.248.102.64']))
result={'status':'PASS','baseline_critical_rank_statistics':data['critical_rank_statistics'],
        'critical_rank_counts':dict(sorted(leaders.items())),
        'rank_medians_us':{item['rank']:item['statistics']['median_us'] for item in profiles},
        'trace_validation_failure':failures,'npu_launched':False}
Path('combine-6364-baseline-analysis.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result,sort_keys=True))
