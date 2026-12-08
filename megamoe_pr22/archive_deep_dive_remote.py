"""确认异常 rank、真实收尾窗口和归档记录的运行来源。"""
import ast
from collections import Counter, defaultdict
import csv
import io
import json
import math
from pathlib import Path
import re
import tarfile


def stats(values):
    a = sorted(values)
    if not a: return None
    def q(p):
        x = p*(len(a)-1)
        return a[math.floor(x)]*(1-x%1)+a[math.ceil(x)]*(x%1)
    return dict(n=len(a),min=a[0],p50=q(.5),p95=q(.95),max=a[-1])


source = Path(ROOT)/'.megamoe-runs/analysis/pr22-provided-archive/full_statistics.json'
saved = json.loads(source.read_text(encoding='utf-8'))
result = dict(read_only=True, archive=ARCHIVE, archive_sha256=saved['archive_sha256'],
              npu_workloads_started=False, cases=[], provenance=[], worker_configuration=[], summary_records=[])
counterpart=Path(ARCHIVE).with_name('pr22-timer0.tar.gz')
result['timer0_counterpart']=dict(path=str(counterpart),exists=counterpart.is_file())
if counterpart.is_file(): result['timer0_counterpart']['bytes']=counterpart.stat().st_size
for case in saved['rank_details']:
    ranks = case['ranks']
    def select(row):
        f = row['families']
        meta_end = f['AIV_METADATA']['last_offset_us']
        combine_end = f['AIV_COMBINE_BLOCK']['last_offset_us']
        return dict(rank=row['rank'],node=row['node'],kernel_us=row['kernel_span_us'],
            metadata_span_us=f['AIV_METADATA']['span_us'],metadata_end_offset_us=meta_end,
            after_metadata_us=row['kernel_span_us']-meta_end,
            after_combine_us=row['kernel_span_us']-combine_end,
            aic_end_sync_us=f['AIC_END_SYNC']['max_lane_union_us'],completion_tags=row['completion_tags'])
    selected = [select(r) for r in ranks]
    ordered = sorted(selected,key=lambda r:r['kernel_us'])
    result['cases'].append(dict(tokens_per_rank=case['tokens_per_rank'],
        fastest=ordered[:3],slowest=ordered[-3:],
        metadata_span_us=stats([r['metadata_span_us'] for r in selected]),
        after_metadata_us=stats([r['after_metadata_us'] for r in selected]),
        after_combine_us=stats([r['after_combine_us'] for r in selected]),
        metadata_over_700us=[r['rank'] for r in selected if r['metadata_span_us']>700],
        completion_tags=dict(sum((Counter(r['completion_tags']) for r in selected),Counter()))))
waits = defaultdict(list)
with tarfile.open(ARCHIVE,mode='r|gz') as archive:
    for member in archive:
        if not member.isfile(): continue
        name, leaf = member.name, Path(member.name).name
        if leaf.endswith(('.commit','.head','.source','.settings','.exit','.txt')) and member.size<=32768:
            text=archive.extractfile(member).read().decode('utf-8',errors='replace')
            item=dict(name=name,bytes=member.size)
            item['full_commit_ids']=sorted(set(re.findall(r'\b[0-9a-f]{40}\b',text)))
            if leaf.endswith('.exit') and text.strip().lstrip('-').isdigit(): item['exit_code']=int(text.strip())
            if leaf.endswith('.head'):
                item['leading_revision']=[m.group(1) for line in text.splitlines() if (m:=re.match(r'^([0-9a-f]{7,40})(?:\s|$)',line))][:4]
            safe_keys={'timer','clock','clock_align','clock_lead_us','clock_align_lead_us','warmups','iterations','repeat','repeats','num_processes','num_tokens','routing','backend','combine_policy','low_latency','hidden','intermediate_hidden','experts','topk','shared'}
            settings={}
            for line in text.splitlines():
                m=re.match(r'\s*([A-Za-z_]+)\s*[=:]\s*([A-Za-z0-9_,. -]{1,160})\s*$',line)
                if m and m.group(1).lower() in safe_keys: settings[m.group(1)]=m.group(2)
            if settings: item['selected_settings']=settings
            result['provenance'].append(item)
        elif leaf=='worker.py' and member.size<=128*1024:
            tree=ast.parse(archive.extractfile(member).read())
            literals={}
            for n in ast.walk(tree):
                if isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name):
                    try:
                        value=ast.literal_eval(n.value)
                        if isinstance(value,(int,float,bool)) or (isinstance(value,(list,tuple)) and len(value)<=16 and all(isinstance(v,(int,float,bool)) for v in value)):
                            literals[n.targets[0].id]=value
                    except (ValueError,TypeError,SyntaxError): pass
            calls=[]
            for n in ast.walk(tree):
                if isinstance(n,ast.Call) and ast.unparse(n.func) in ('range','MegaMoECase','deep_gemm.SymmBuffer','ClockAlign','init_dist','select_pod_union_flash_policy'):
                    def value(node):
                        if isinstance(node,ast.Name): return literals.get(node.id,'variable:'+node.id)
                        try: return ast.literal_eval(node)
                        except (ValueError,TypeError,SyntaxError): return 'dynamic_expression'
                    calls.append(dict(function=ast.unparse(n.func),arguments=[value(a) for a in n.args],keywords={k.arg:value(k.value) for k in n.keywords if k.arg}))
            result['worker_configuration'].append(dict(name=name,numeric_assignments=literals,selected_calls=calls))
        elif leaf.startswith('summary_') and leaf.endswith('.log') and member.size<=65536:
            text=archive.extractfile(member).read().decode(errors='replace')
            records=[]
            for line in text.splitlines():
                try:
                    obj=json.loads(line[line.index('{'):])
                    if isinstance(obj,dict):
                        allowed={'bs','tokens','num_tokens','rank','ranks','finite','nonzero','correct','correctness','timer','clock','clock_align','kernel_us','kernel_span_us','events','input_bytes','input_element_size','payload_bytes','warmups','iterations','ep','world_size','hidden','intermediate_hidden','experts','topk','shared'}
                        records.append({k:v for k,v in obj.items() if k in allowed and isinstance(v,(int,float,bool,str))})
                except (ValueError,TypeError): pass
            result['summary_records'].append(dict(name=name,records=records))
        elif leaf.endswith('_timer.csv'):
            m=re.search(r'case\d+_bs(\d+)_shared\d+/rank(\d+)_timer.csv$',name)
            if not m: continue
            bs,rank=map(int,m.groups())
            text=archive.extractfile(member).read().decode('utf-8-sig')
            for row in csv.DictReader(io.StringIO(text,newline='')):
                if row['family']!='AIV_FINAL_CROSS_RANK_WAIT': continue
                lane=row['lane'];core=int(row['core'])
                index=2*core+(lane=='AIV1')
                role='has_output_tokens' if index<bs else 'no_output_tokens'
                duration=(int(row['end_cycle'])-int(row['start_cycle']))/1000
                waits[(bs,role)].append(duration)
result['cross_rank_wait_by_reducer_role']=[dict(tokens_per_rank=bs,role=role,duration_us_across_lane_events=stats(v)) for (bs,role),v in sorted(waits.items())]
destination=source.with_name('deep_dive.json')
destination.write_text(json.dumps(result,indent=2),encoding='utf-8')
result['green_saved_report']=str(destination)
print(json.dumps(result))
