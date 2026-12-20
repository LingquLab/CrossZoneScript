"""Measure prior task-owned profile sizes, then run a small unprofiled check."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import sys
import combine_ep16_correctness as runner
import combine_63_trace_probe as single

CODE=r'''from pathlib import Path
import json,shutil
roots=['/home/cyj/combine-6364-bs256-perf-4467a65c0a5b/profile',
       '/home/cyj/combine-6364-stage-profile-b80ae775f99b/profile']
sizes=[]
for name in roots:
    root=Path(name)
    files=[path for path in root.rglob('*') if path.is_file() and not path.is_symlink()]
    sizes.append({'directory':name,'files':len(files),'bytes':sum(path.stat().st_size for path in files)})
print('CZD_PROFILE_STORAGE '+json.dumps({'host':host,'free_bytes':shutil.disk_usage('/home/cyj').free,'task_profiles':sizes}))
'''
with ThreadPoolExecutor(max_workers=2) as pool:
    sizes=list(pool.map(lambda host:runner.remote_program(host,'host='+repr(host)+'\n'+CODE,
                                                         'CZD_PROFILE_STORAGE ',45),['7.248.102.63','7.248.102.64']))
Path('combine-6364-storage-budget.json').write_text(json.dumps(sizes,indent=2),encoding='utf-8')
print(json.dumps({'storage':sizes,'npu_launched':False},sort_keys=True))
sys.exit(single.main('e51868ada6c36639451a8c4047da0fae3639a117',profiling=False))
