"""Aggregate raw kernel/task records without summing separate task kinds."""
import csv,hashlib,json,math,statistics,sys
from pathlib import Path

def describe(values):
    s=sorted(values);pos=(len(s)-1)*.95;lo=math.floor(pos);hi=math.ceil(pos)
    mean=statistics.mean(values);sd=statistics.stdev(values)
    return {'count':len(values),'mean':mean,'median':statistics.median(values),'min':min(values),'max':max(values),'p95':s[lo]+(s[hi]-s[lo])*(pos-lo),'standard_deviation':sd,'standard_deviation_ddof':1,'coefficient_of_variation':sd/mean if mean else None}

def aggregate(root):
    ranks={};all_samples=[];identities=[];hardware=[]
    for node in sorted((root/'nodes').glob('worker-*')):
        state=json.loads((node/'node-status.json').read_text());assert state['status']=='PASS',state
        hardware.append(json.loads((node/'hardware.json').read_text()))
        for directory in sorted((node/'ranks').glob('rank*')):
            result=json.loads((directory/'result.json').read_text());meta=json.loads((directory/'metadata.json').read_text())
            assert json.loads((directory/'process-complete.json').read_text())['status']=='PASS'
            assert result['status']=='PASS' and result['rank']==meta['rank']
            rank=meta['rank'];assert rank not in ranks
            assert meta['source_revision']=='132861d9c2a93efb76dec0a8b4d0aafbdc50b3ff'
            assert meta['submitted_calls']==30 and meta['discarded_calls']==5 and meta['retained_calls']==25
            raw=directory/result['raw_profiler_file'];assert hashlib.sha256(raw.read_bytes()).hexdigest()==result['raw_profiler_sha256']
            with (directory/'kernel-samples.csv').open() as f:samples=list(csv.DictReader(f))
            per_rank={}
            for task in {r['task_type'] for r in samples}:
                group=sorted([r for r in samples if r['task_type']==task],key=lambda r:int(r['call_index']))
                assert len(group)==30 and [int(r['call_index']) for r in group]==list(range(30))
                assert all(r['kernel_name']=='megamoe_pooled_full5_stage4' for r in group)
                kept=group[5:]
                per_rank[task]={'duration_us':describe([float(r['duration_us']) for r in kept]),'wait_us':describe([float(r['wait_us']) for r in kept]) if all(r['wait_us'] for r in kept) else None}
                all_samples.extend(group)
            ranks[rank]={'rank':rank,'physical_worker':state['worker'],'local_device':meta['local_rank'],'task_types':per_rank}
            identities.append((meta['kernel_sha256'],meta['host_adapter_sha256'],meta['torch'],meta['torch_npu']))
    assert set(ranks)==set(range(64)),('rank set',sorted(ranks))
    assert len(set(identities))==1,'cross-rank binary/framework mismatch'
    task_types={r['task_type'] for r in all_samples};summary=[]
    for task in sorted(task_types):
        rows=[r for r in all_samples if r['task_type']==task and int(r['call_index'])>=5]
        assert len(rows)==1600
        means={rank:ranks[rank]['task_types'][task]['duration_us']['mean'] for rank in ranks}
        summary.append({'kernel_name':'megamoe_pooled_full5_stage4','task_type':task,'pooled_duration_us':describe([float(r['duration_us']) for r in rows]),'pooled_wait_us':describe([float(r['wait_us']) for r in rows]) if all(r['wait_us'] for r in rows) else None,'max_rank_kernel_duration_per_iteration_us':describe([max(float(r['duration_us']) for r in rows if int(r['call_index'])==i) for i in range(5,30)]),'fastest_mean_rank':min(means,key=means.get),'slowest_mean_rank':max(means,key=means.get),'per_rank_mean_us':describe(list(means.values()))})
    result={'status':'PASS','ranks':64,'raw_calls_per_rank':30,'formal_calls_per_rank':25,'raw_files_sha256_reverified':64,'kernel_details':summary,'per_rank':[ranks[r] for r in sorted(ranks)],'binary_identity':{'kernel_sha256':identities[0][0],'host_adapter_sha256':identities[0][1],'torch':identities[0][2],'torch_npu':identities[0][3]},'hardware':hardware,'runtime_configuration_lines':sorted({line.strip() for f in (root/'nodes').glob('worker-*/rank*.stdout') for line in f.read_text(errors='replace').splitlines() if line.startswith(('FULL5_CONFIG','[TILEXR-PORTS]','FULL5_REG','CONTINUOUS_VERIFY'))}),'end_to_end_latency_measured':False,'separate_kernel_tasks_summed':False,'kernel_instrumented':False,'source_revision':'132861d9c2a93efb76dec0a8b4d0aafbdc50b3ff'}
    (root/'analysis.json').write_text(json.dumps(result,indent=2))
    with (root/'all-kernel-samples.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=list(all_samples[0]));writer.writeheader();writer.writerows(all_samples)
    return result
if __name__=='__main__':print('__FULL5_ANALYSIS__'+json.dumps(aggregate(Path(sys.argv[1]))),flush=True)
