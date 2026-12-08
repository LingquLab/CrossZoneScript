"""按批次验证 timer0 PMU 对照，并提取两份归档的配置字段。"""
import ast
from collections import Counter,defaultdict
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import tarfile


def stats(a):
    a=sorted(a)
    if not a:return None
    def q(p):
        x=(len(a)-1)*p
        return a[math.floor(x)]*(1-x%1)+a[math.ceil(x)]*(x%1)
    return dict(n=len(a),min=a[0],p50=q(.5),p95=q(.95),max=a[-1],mean=sum(a)/len(a))


SAFE={'timer','clock','clock_align','clock-align','routing','bs','batch_sizes','batches','force_mte','force-mte','combine_policy','low_latency','ll','warmups','iterations','num_tokens','num_processes','commit','revision','hidden','intermediate_hidden','experts','topk','shared','world_size','ep'}
def settings(text):
    for loader in (json.loads,ast.literal_eval):
        try:
            value=loader(text)
            if isinstance(value,dict): return {k:v for k,v in value.items() if k.lower() in SAFE}
        except (ValueError,TypeError,SyntaxError): pass
    found={}
    for key,value in re.findall(r'([A-Za-z_-]+)\s*[=:]\s*([A-Za-z0-9_,.\[\] -]+)',text):
        if key.lower() in SAFE:found[key]=value[:160]
    return found


result=dict(read_only=True,npu_workloads_started=False,archives=[],pmu_groups=[])
all_samples=defaultdict(dict)
for path in (Path(ARCHIVE),Path(ARCHIVE).with_name('pr22-timer0.tar.gz')):
    info=dict(path=str(path),bytes=path.stat().st_size,sha256=hashlib.sha256(path.read_bytes()).hexdigest(),provenance=[],exit_records=[],failure_markers=[],worker_parameters=[],pmu_csv_count=0,profile_json_count=0)
    with tarfile.open(path,mode='r|gz') as archive:
        for member in archive:
            if not member.isfile():continue
            name,leaf=member.name,Path(member.name).name
            if leaf.endswith(('.settings','.commit','.head','.source','.exit')) and member.size<=32768:
                text=archive.extractfile(member).read().decode(errors='replace')
                item=dict(name=name,full_commit_ids=sorted(set(re.findall(r'\b[0-9a-f]{40}\b',text))))
                if leaf.endswith('.settings'):item['settings']=settings(text)
                if leaf.endswith('.exit'):
                    item['exit_code']=int(text.strip()) if text.strip().lstrip('-').isdigit() else None
                    info['exit_records'].append(item)
                info['provenance'].append(item)
            elif leaf in ('STOP','ep64-failure.txt'):
                marker=dict(name=name,bytes=member.size)
                if leaf=='ep64-failure.txt' and member.size<=4096:
                    text=archive.extractfile(member).read().decode(errors='replace')
                    marker['mentions']=[token for token in ('timeout','Timeout','RuntimeError','exited','failed','FAIL','collect','rank','node','Permission') if token in text]
                    marker['node_numbers']=re.findall(r'node\s*(\d+)',text)
                info['failure_markers'].append(marker)
            elif leaf=='worker.py' and member.size<=128*1024:
                tree=ast.parse(archive.extractfile(member).read())
                record=dict(name=name,range_arguments=[],environment_defaults={},profiling_call_keywords=[],run_fused_timer_keywords=[])
                def value(n):
                    try:return ast.literal_eval(n)
                    except (ValueError,TypeError,SyntaxError):return 'dynamic_expression'
                for n in ast.walk(tree):
                    if not isinstance(n,ast.Call):continue
                    target=ast.unparse(n.func)
                    if target=='range':record['range_arguments'].append([value(a) for a in n.args])
                    if target=='os.getenv' and n.args:
                        key=value(n.args[0])
                        if isinstance(key,str) and not any(t in key.lower() for t in ('password','secret','token','key','auth','proxy')):
                            record['environment_defaults'][key]=value(n.args[1]) if len(n.args)>1 else None
                    if target=='bench_msprof':record['profiling_call_keywords'].append({k.arg:value(k.value) for k in n.keywords if k.arg})
                    if target.endswith('case.run_fused'):record['run_fused_timer_keywords'].append({k.arg:value(k.value) for k in n.keywords if k.arg in ('timer','low_latency')})
                info['worker_parameters'].append(record)
            elif leaf.endswith('_msprof.csv'):
                m=re.search(r'^(.*)/node(\d+)/case\d+_bs(\d+)_shared(\d+)/rank(\d+)_msprof.csv$',name)
                if not m:continue
                variant,node,bs,shared,rank=m.groups()
                rows=list(csv.DictReader(io.StringIO(archive.extractfile(member).read().decode('utf-8-sig'),newline='')))
                header=list(rows[0]) if rows else []
                durations=[float(r['duration_us']) for r in rows] if rows and 'duration_us' in rows[0] else []
                iterations=[int(r['iteration']) for r in rows] if rows and 'iteration' in rows[0] else []
                all_samples[(variant,int(bs),int(shared))][int(rank)]=dict(node=int(node),durations=durations,ordered_30=iterations==list(range(1,31)),header=header,valid=bool(durations) and all(math.isfinite(x) and x>0 for x in durations))
                info['pmu_csv_count']+=1
            elif leaf.startswith('msprof_') and leaf.endswith('.json'):
                info['profile_json_count']+=1
    result['archives'].append(info)
for (variant,bs,shared),ranks in sorted(all_samples.items()):
    complete=set(ranks)==set(range(64)) and all(v['ordered_30'] and v['valid'] for v in ranks.values())
    item=dict(variant=variant,tokens_per_rank=bs,shared=shared,ranks=len(ranks),missing_ranks=sorted(set(range(64))-set(ranks)),complete_64x30=complete,
              invalid_ranks=[rank for rank,v in ranks.items() if not(v['ordered_30'] and v['valid'])],
              pooled_duration_us=stats([x for v in ranks.values() for x in v['durations']]))
    if complete:
        per_iteration=[max(ranks[rank]['durations'][i] for rank in range(64)) for i in range(30)]
        item['per_iteration_slowest_rank_us']=stats(per_iteration)
        item['per_iteration_slowest_samples_us']=per_iteration
    result['pmu_groups'].append(item)
destination=Path(ROOT)/'.megamoe-runs/analysis/pr22-provided-archive/timer0_inventory_and_pmu.json'
destination.write_text(json.dumps(result,indent=2),encoding='utf-8')
result['green_saved_report']=str(destination)
print(json.dumps(result))
