"""Read existing diagnostic profiling while the NPUs are occupied."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import combine_ep16_correctness as runner

CODE=r'''from pathlib import Path
import csv,json,re
root=Path('/home/cyj/combine-6364-stage-profile-b80ae775f99b/profile')
reports=[]
for rank in ranks:
    files=sorted((root/'profiler'/('rank-'+str(rank))).rglob('op_summary*.csv'))
    selected=[]
    columns=[]
    for path in files:
        with path.open(encoding='utf-8-sig',newline='') as source:
            reader=csv.DictReader(source)
            columns=reader.fieldnames or []
            for row in reader:
                names=' '.join(str(v) for k,v in row.items() if k and 'name' in k.lower())
                if 'pooled_combine_snapshot_trace' in names:
                    values={}
                    for key,value in row.items():
                        if not key or not re.search(r'ratio|utilization|(?:scalar|vec|mte|aiv).*?(?:time|cycle)|task.*duration',key,re.I):
                            continue
                        try:
                            values[key]=float(value.rstrip('%'))
                        except (ValueError,AttributeError):
                            pass
                    selected.append(values)
    reports.append({'rank':rank,'csv_files':len(files),'matching_tasks':len(selected),'first_task_metrics':selected[:1],
                    'columns':columns if not selected else []})
build=Path('/home/cyj/DeepGEMM-Ascend-combine-8dba15f0ce95-lf/.build/pooled_combine_trace/trace-build-summary.json')
print('CZD_EXISTING_PROFILE '+json.dumps({'host':host,'profiles':reports,'new_evidence_build_exists':build.is_file(),'read_only':True}))
'''

def probe(item):
    host,ranks=item
    return runner.remote_program(host,'host='+repr(host)+'\nranks='+repr(ranks)+'\n'+CODE,'CZD_EXISTING_PROFILE ',45)

with ThreadPoolExecutor(max_workers=2) as pool:
    results=list(pool.map(probe,[('7.248.102.63',[0,1]),('7.248.102.64',[8,9])]))
Path('combine-6364-existing-pipeline.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
print(json.dumps({'hosts':results,'npu_launched':False}))
