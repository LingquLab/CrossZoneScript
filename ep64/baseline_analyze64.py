import concurrent.futures,hashlib,json,os,shlex,shutil,subprocess,time
from pathlib import Path
REV='9c2730099c5ce95548ef617218a0b4bd5b8d26a1'
EXT='228abbb72f803eb2b8ecc61fbe44fba90888564cc0523c32a53e3d088b9981ab'
RUN='/dev/shm/codex-megamoe-ep64-base9c273-bs256-run01'
ROOT=Path.cwd()/'baseline9c273-run01';assert (ROOT/'result.json').exists()
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
SSH=str(native) if native.is_file() else shutil.which('ssh')
HOSTS=['ep64-'+str(n) for n in range(57,65)]
def runtime(n):return '/dev/shm/codex-megamoe-ep64-base9c273-bs256-20261215'
def command(alias,cmd):return [SSH,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=15',alias,cmd]
def remote(n,code,label,timeout=60,payload=None):
 code='\n'.join(k+'='+repr(v) for k,v in dict(REV=REV,EXT=EXT,RUN=RUN,RUNTIME=runtime(n),NODE=n-57).items())+'\n'+code
 p=subprocess.run(command('ep64-'+str(n),'docker exec '+('-i ' if payload else '')+'deepep_test python3 -c '+shlex.quote(code)),input=payload,capture_output=True,timeout=timeout)
 (ROOT/(str(n)+'-'+label+'.stdout')).write_bytes(p.stdout);(ROOT/(str(n)+'-'+label+'.stderr')).write_bytes(p.stderr)
 assert p.returncode==0,'Failed remote '+str(n)+' '+label
 return json.loads([x for x in p.stdout.decode().splitlines() if x.startswith('{')][-1])
import math,statistics
def describe(values):
    ordered = sorted(values)
    position = (len(values) - 1) * .95
    lo, hi = math.floor(position), math.ceil(position)
    mean = statistics.mean(values)
    deviation = statistics.stdev(values) if len(values) > 1 else 0
    return dict(count=len(values), mean=mean, median=statistics.median(values),
                min=min(values), max=max(values), p95=ordered[lo] + (ordered[hi] - ordered[lo]) * (position - lo),
                standard_deviation=deviation, standard_deviation_ddof=1,
                coefficient_of_variation=deviation / mean if mean else None)


def first(row, names, required=True):
    for name in names:
        if row.get(name, "").strip():
            return row[name]
    if required:
        raise ValueError(f"Missing columns {names}; fields={list(row)}")
    return None


COLLECT='import csv,json,math,statistics\nfrom pathlib import Path\ndef describe(values):\n    ordered = sorted(values)\n    position = (len(values) - 1) * .95\n    lo, hi = math.floor(position), math.ceil(position)\n    mean = statistics.mean(values)\n    deviation = statistics.stdev(values) if len(values) > 1 else 0\n    return dict(count=len(values), mean=mean, median=statistics.median(values),\n                min=min(values), max=max(values), p95=ordered[lo] + (ordered[hi] - ordered[lo]) * (position - lo),\n                standard_deviation=deviation, standard_deviation_ddof=1,\n                coefficient_of_variation=deviation / mean if mean else None)\n\n\ndef first(row, names, required=True):\n    for name in names:\n        if row.get(name, "").strip():\n            return row[name]\n    if required:\n        raise ValueError(f"Missing columns {names}; fields={list(row)}")\n    return None\n\n\ndef collect():\n    root=Path(RUN)/"results"\n    ranks=[]\n    grouped={}\n    for rank in range(NODE*8,(NODE+1)*8):\n        directory = root / f"rank{rank:04d}"\n        metadata = json.loads((directory / "metadata.json").read_text())\n        assert metadata[\'revision\']==REV and metadata[\'extension_sha256\']==EXT\n        assert metadata[\'num_tokens\']==256 and metadata[\'world_size\']==64\n        runtime=Path(metadata[\'extension\']).parents[2]\n        manifest=json.loads((runtime/\'manifest.json\').read_text())\n        assert metadata[\'headers\']==manifest[\'headers\']\n        correctness = json.loads((directory / "correctness.json").read_text())\n        assert correctness["status"] == "PASS"\n        candidates = sorted(directory.rglob("kernel_details*.csv"))\n        assert len(candidates) == 1, (rank, candidates)\n        timeline_path = candidates[0].with_name("trace_view.json")\n        timeline_data = json.loads(timeline_path.read_text())\n        events = timeline_data.get("traceEvents", []) if isinstance(timeline_data, dict) else timeline_data\n        observed_exp_calls = sum(event.get("ph") == "X" and event.get("name") == "aten::exp" for event in events)\n        observed_allreduce_calls = sum(event.get("ph") == "X" and event.get("name") == "c10d::allreduce_" for event in events)\n        assert observed_exp_calls == 20, (rank, observed_exp_calls)\n        assert observed_allreduce_calls == 1, (rank, observed_allreduce_calls)\n        timeline = {}\n        for event in events:\n            if event.get("ph") != "X" or "mega_moe_impl" not in event.get("name", ""):\n                continue\n            key = (event["name"], float(event["ts"]))\n            assert key not in timeline, (rank, "duplicate timeline kernel", key)\n            timeline[key] = event\n        records = {}\n        with candidates[0].open(encoding="utf-8-sig", newline="") as stream:\n            for row in csv.DictReader(stream):\n                matches = [row.get(k, "") for k in ("Name", "Kernel Name", "KernelName", "Type", "Op Name")\n                           if "mega_moe_impl" in row.get(k, "")]\n                if not matches:\n                    continue\n                name = matches[0]\n                start = float(first(row, ("Start Time(us)", "Task Start Time(us)")))\n                duration = float(first(row, ("Duration(us)", "Task Duration(us)")))\n                kind_source = "Task Type" if row.get("Task Type", "").strip() not in ("", "N/A") else "Accelerator Core"\n                kind = row.get(kind_source, "").strip()\n                if kind in ("", "N/A"):\n                    event = timeline[(name, start)]\n                    assert abs(duration - float(event["dur"])) <= .001, (rank, "duration mismatch", start)\n                    kind = event["args"]["Task Type"]\n                    assert kind not in ("", "N/A")\n                    kind_source = "trace_view.json args.Task Type; joined by kernel name and start time"\n                raw_wait = first(row, ("Wait Time(us)", "Task Wait Time(us)"), required=False)\n                wait = float(raw_wait) if raw_wait is not None else None\n                assert math.isfinite(duration) and duration >= 0\n                records.setdefault((name, kind, kind_source), []).append((start, duration, wait))\n        assert records, (rank, "no target kernel records")\n        detail = []\n        for key, rows in records.items():\n            rows.sort()\n            assert len(rows) == 30, (rank, key, len(rows))\n            retained = rows[5:]\n            durations = [r[1] for r in retained]\n            waits = [r[2] for r in retained]\n            detail.append(dict(kernel_name=key[0], task_type=key[1], task_type_source=key[2], submitted=30, retained=25,\n                               samples_us=durations, wait_samples_us=waits, duration_us=describe(durations),\n                               wait_us=describe(waits) if all(v is not None for v in waits) else None))\n            grouped.setdefault(key, {})[rank] = retained\n        ranks.append(dict(rank=rank, kernel_details=detail, metadata={k:v for k,v in metadata.items() if k not in ("headers","loaded_communication_libraries")},\n                          observed_exp_calls=observed_exp_calls, observed_allreduce_calls=observed_allreduce_calls,\n                          clock_alignment=json.loads((directory / "clock_alignment.json").read_text())))\n    print(json.dumps(dict(ranks=ranks)))\ncollect()\n'

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:hosts=list(pool.map(lambda n:remote(n,COLLECT,'analysis',120),range(57,65)))
ranks=sorted([r for h in hosts for r in h['ranks']],key=lambda r:r['rank'])
assert [r['rank'] for r in ranks]==list(range(64))
assert len({json.dumps(r['metadata']['communication_library_sha256'],sort_keys=True) for r in ranks})==1
keys={(d['kernel_name'],d['task_type']) for r in ranks for d in r['kernel_details']}
summary=[]
for name,kind in sorted(keys):
 byrank={r['rank']:next(d for d in r['kernel_details'] if (d['kernel_name'],d['task_type'])==(name,kind)) for r in ranks}
 durations=[v for d in byrank.values() for v in d['samples_us']]
 waits=[v for d in byrank.values() for v in d['wait_samples_us']]
 means={r:d['duration_us']['mean'] for r,d in byrank.items()}
 iterations=[dict(iteration=i+6,**describe([d['samples_us'][i] for d in byrank.values()])) for i in range(25)]
 summary.append(dict(kernel_name=name,task_type=kind,pooled_duration_us=describe(durations),pooled_wait_us=describe(waits) if all(x is not None for x in waits) else None,rank_means_us=describe(list(means.values())),fastest_mean_rank=min(means,key=means.get),slowest_mean_rank=max(means,key=means.get),slowest_rank_per_iteration_us=describe([i['max'] for i in iterations]),per_iteration=iterations,per_rank=[dict(rank=r,duration_us=d['duration_us'],wait_us=d['wait_us']) for r,d in byrank.items()]))
metadata=ranks[0]['metadata']
assert all(r['observed_exp_calls']==20 and r['observed_allreduce_calls']==1 for r in ranks)
report=dict(status='PASS',revision=REV,ranks=64,submitted_per_rank=30,retained_per_rank=25,kernel_details=summary,metadata=metadata,end_to_end_latency=None,aiv_metadata='separate diagnostic timer, excluded from performance duration',correctness_reference='native MTE fused path, same inputs/weights, not independent mathematical reference',evidence_location=RUN)
(ROOT/'statistics-full.json').write_text(json.dumps(dict(report=report,rank_details=ranks),indent=2))
launch=json.loads((ROOT/'launch.json').read_text())
report['all_idle_at_launch']=all(x['all_idle'] for x in launch['occupancy'])
report['health_at_launch']=[dict(alias=x['alias'],devices=x.get('health',[])) for x in launch['occupancy']]
(ROOT/'statistics.json').write_text(json.dumps(report,indent=2))

optimized=json.loads((Path.cwd()/'inline512-run01'/'statistics.json').read_text())
assert optimized['revision']=='bf7613129092225bb1c8fdd264b46621e502b9ce'
config_fields=('torch','torch_npu','runtime_root','communication_library_sha256','world_size','num_tokens','hidden','topk','intermediate_hidden','experts','shared_experts','routing','dispatch_urma_write','combine_urma','low_latency','timer_in_performance','timer_diagnostic_samples','padding_dtype','padding_shape','padding_calls','submitted_calls','discarded_calls','retained_calls')
assert all(report['metadata'][k]==optimized['metadata'][k] for k in config_fields),'Comparison configuration mismatch'
assert len(summary)==len(optimized['kernel_details'])==1,'Compare multiple kernel/task groups separately'
base=summary[0];opt=optimized['kernel_details'][0]
assert base['task_type']==opt['task_type']
comparison=dict(baseline_revision=REV,optimized_revision=optimized['revision'],matching_configuration_fields=list(config_fields),baseline_duration_us=base['pooled_duration_us'],optimized_duration_us=opt['pooled_duration_us'],optimized_mean_reduction_percent=(1-opt['pooled_duration_us']['mean']/base['pooled_duration_us']['mean'])*100,optimized_median_reduction_percent=(1-opt['pooled_duration_us']['median']/base['pooled_duration_us']['median'])*100,optimized_p95_reduction_percent=(1-opt['pooled_duration_us']['p95']/base['pooled_duration_us']['p95'])*100,baseline_slowest_rank_per_iteration_us=base['slowest_rank_per_iteration_us'],optimized_slowest_rank_per_iteration_us=opt['slowest_rank_per_iteration_us'],scope='Separate runs with identical preparation and capture. Kernel/task duration. No end-to-end or repeated-run significance claim.')
report['comparison']=comparison
import csv,io
out=Path(r'C:\Users\l00654177\Desktop\URMA技术报告\megamoe')/'ep64_bs256_9c273009_baseline'
out.mkdir(parents=True,exist_ok=True)
(out/'statistics.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
(out/'comparison.json').write_text(json.dumps(comparison,ensure_ascii=False,indent=2),encoding='utf-8')
with (out/'per_rank.csv').open('w',encoding='utf-8-sig',newline='') as stream:
 w=csv.writer(stream);w.writerow(['rank','metric','count','mean_us','median_us','min_us','max_us','p95_us','standard_deviation_us','cv_percent'])
 for row in base['per_rank']:
  for metric in ('duration_us','wait_us'):
   d=row[metric]
   if d:w.writerow([row['rank'],metric,d['count'],d['mean'],d['median'],d['min'],d['max'],d['p95'],d['standard_deviation'],d['coefficient_of_variation']*100])
with (out/'per_iteration.csv').open('w',encoding='utf-8-sig',newline='') as stream:
 w=csv.writer(stream);w.writerow(['iteration','count','mean_us','median_us','min_us','max_us','p95_us','standard_deviation_us','cv_percent'])
 for d in base['per_iteration']:w.writerow([d['iteration'],d['count'],d['mean'],d['median'],d['min'],d['max'],d['p95'],d['standard_deviation'],d['coefficient_of_variation']*100])
text='# EP64 BS=256 基线与 inline512 对比\n\n'
text+='基线提交为 '+REV+'，对比提交为 '+optimized['revision']+'。64 卡正确性均通过，每卡 30 次调用，去掉前 5 次，各保留 1600 个样本。\n\n'
text+='每卡 BS=256，H=5120，I=2304，TopK=6，384 routed expert、1 shared expert，balanced，V0，low-latency，URMA Dispatch + Combine，关闭 RMSNorm。AllReduce 后一次同步，再执行 20 次 [20000,30000] BF16 exp 和连续 30 次 MegaMoE，窗口内无额外同步、读回或辅助算子。初始化、JIT、ClockAlign、正确性和 timer 诊断在窗口之前完成。\n\n'
text+='| 版本 | Mean µs | Median µs | Min µs | Max µs | P95 µs | 标准差 µs | CV % |\n| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |\n'
for label,d in [('9c273009 baseline',base['pooled_duration_us']),('bf76131 inline512',opt['pooled_duration_us'])]:
 text+='| '+label+' | '+' | '.join(f"{d[k]:.6f}" for k in ('mean','median','min','max','p95','standard_deviation'))+f" | {d['coefficient_of_variation']*100:.6f} |\n"
text+=f"\ninline512 平均耗时下降 {comparison['optimized_mean_reduction_percent']:.3f}%。这来自不同时间的两次采集，不构成多轮重复的稳定加速证明。以上为 {base['task_type']} kernel/task duration，wait 单独列在 statistics.json 和 per_rank.csv，未测端到端时延。AIV_METADATA 为独立 timer 诊断，不计入性能 duration。\n\n"
text+='正确性参考为同权重同输入的 native MTE 融合路径，并非独立数学参考。按内核名和 Task Type 分组核对 30 次，按时间保留后 25 次，未相加重叠任务。标准差 ddof=1，P95 线性插值。\n\n'
text+='所有卡的原始采集目录为 '+RUN+'/results/rankNNNN，位于 /dev/shm，重启后会丢失。49 个基线头文件按 manifest 校验，扩展 SHA256 为 '+EXT+'。源码归档 SHA256 为 ee428890f02d0af1f50fdf5d94cb4f568a1c0733a5840506588c3b5fa795d491，运行包 SHA256 为 8cf1fdf4decc85f0383aa13e003868762972a4c455e0271510a071a1159171cb。全部配置、通信库哈希及启动前健康状态见 statistics.json。逐卡统计见 per_rank.csv，逐轮波动见 per_iteration.csv。\n'
(out/'report.md').write_text(text,encoding='utf-8')
report['green_report_directory']=str(out)
(ROOT/'statistics.json').write_text(json.dumps(report,indent=2))
# Return a compact health summary. Full device records remain in the saved report.
report['health_at_launch']=[dict(alias=x['alias'],query_successes=sum(d.get('exit')==0 for d in x['devices']),health_lines=sorted({line for d in x['devices'] for line in d.get('health_lines',[])})) for x in report['health_at_launch']]
print(json.dumps(report,ensure_ascii=False))
