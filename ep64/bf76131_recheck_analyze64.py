import concurrent.futures,hashlib,json,os,shlex,shutil,subprocess,time
from pathlib import Path
REV='bf7613129092225bb1c8fdd264b46621e502b9ce'
EXT='b96a535560bf447eb7022bd345af75fe285848b0a737101e84f2d4387c2ea20b'
RUN='/dev/shm/codex-megamoe-ep64-bf76131-bs256-recheck01'
ROOT=Path.cwd()/'bf76131-recheck01';assert (ROOT/'result.json').exists()
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
SSH=str(native) if native.is_file() else shutil.which('ssh')
HOSTS=['ep64-'+str(n) for n in range(57,65)]
def runtime(n):return ('/dev/shm/' if n in (58,64) else '/home/')+'codex-megamoe-ep64-bf76131-bs256-20261215'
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


COLLECT='import csv,json,math,statistics\nfrom pathlib import Path\ndef describe(values):\n    ordered = sorted(values)\n    position = (len(values) - 1) * .95\n    lo, hi = math.floor(position), math.ceil(position)\n    mean = statistics.mean(values)\n    deviation = statistics.stdev(values) if len(values) > 1 else 0\n    return dict(count=len(values), mean=mean, median=statistics.median(values),\n                min=min(values), max=max(values), p95=ordered[lo] + (ordered[hi] - ordered[lo]) * (position - lo),\n                standard_deviation=deviation, standard_deviation_ddof=1,\n                coefficient_of_variation=deviation / mean if mean else None)\n\n\ndef first(row, names, required=True):\n    for name in names:\n        if row.get(name, "").strip():\n            return row[name]\n    if required:\n        raise ValueError(f"Missing columns {names}; fields={list(row)}")\n    return None\n\n\ndef collect():\n    root=Path(RUN)/"results"\n    ranks=[]\n    grouped={}\n    for rank in range(NODE*8,(NODE+1)*8):\n        directory = root / f"rank{rank:04d}"\n        metadata = json.loads((directory / "metadata.json").read_text())\n        assert metadata[\'revision\']==REV and metadata[\'extension_sha256\']==EXT\n        assert metadata[\'num_tokens\']==256 and metadata[\'world_size\']==64\n        assert metadata[\'timer_diagnostic_samples\']==0 and metadata[\'timer_in_performance\'] is False\n        assert not list(directory.glob(\'native-timer-*\'))\n        runtime=Path(metadata[\'extension\']).parents[2]\n        manifest=json.loads((runtime/\'manifest.json\').read_text())\n        assert metadata[\'headers\']==manifest[\'headers\']\n        correctness = json.loads((directory / "correctness.json").read_text())\n        assert correctness["status"] == "PASS"\n        candidates = sorted(directory.rglob("kernel_details*.csv"))\n        assert len(candidates) == 1, (rank, candidates)\n        timeline_path = candidates[0].with_name("trace_view.json")\n        timeline_data = json.loads(timeline_path.read_text())\n        events = timeline_data.get("traceEvents", []) if isinstance(timeline_data, dict) else timeline_data\n        observed_exp_calls = sum(event.get("ph") == "X" and event.get("name") == "aten::exp" for event in events)\n        observed_allreduce_calls = sum(event.get("ph") == "X" and event.get("name") == "c10d::allreduce_" for event in events)\n        assert observed_exp_calls == 20, (rank, observed_exp_calls)\n        assert observed_allreduce_calls == 1, (rank, observed_allreduce_calls)\n        timeline = {}\n        for event in events:\n            if event.get("ph") != "X" or "mega_moe_impl" not in event.get("name", ""):\n                continue\n            key = (event["name"], float(event["ts"]))\n            assert key not in timeline, (rank, "duplicate timeline kernel", key)\n            timeline[key] = event\n        records = {}\n        with candidates[0].open(encoding="utf-8-sig", newline="") as stream:\n            for row in csv.DictReader(stream):\n                matches = [row.get(k, "") for k in ("Name", "Kernel Name", "KernelName", "Type", "Op Name")\n                           if "mega_moe_impl" in row.get(k, "")]\n                if not matches:\n                    continue\n                name = matches[0]\n                start = float(first(row, ("Start Time(us)", "Task Start Time(us)")))\n                duration = float(first(row, ("Duration(us)", "Task Duration(us)")))\n                kind_source = "Task Type" if row.get("Task Type", "").strip() not in ("", "N/A") else "Accelerator Core"\n                kind = row.get(kind_source, "").strip()\n                if kind in ("", "N/A"):\n                    event = timeline[(name, start)]\n                    assert abs(duration - float(event["dur"])) <= .001, (rank, "duration mismatch", start)\n                    kind = event["args"]["Task Type"]\n                    assert kind not in ("", "N/A")\n                    kind_source = "trace_view.json args.Task Type; joined by kernel name and start time"\n                raw_wait = first(row, ("Wait Time(us)", "Task Wait Time(us)"), required=False)\n                wait = float(raw_wait) if raw_wait is not None else None\n                assert math.isfinite(duration) and duration >= 0\n                records.setdefault((name, kind, kind_source), []).append((start, duration, wait))\n        assert records, (rank, "no target kernel records")\n        detail = []\n        for key, rows in records.items():\n            rows.sort()\n            assert len(rows) == 30, (rank, key, len(rows))\n            retained = rows[5:]\n            durations = [r[1] for r in retained]\n            waits = [r[2] for r in retained]\n            detail.append(dict(kernel_name=key[0], task_type=key[1], task_type_source=key[2], submitted=30, retained=25,\n                               samples_us=durations, wait_samples_us=waits, duration_us=describe(durations),\n                               wait_us=describe(waits) if all(v is not None for v in waits) else None))\n            grouped.setdefault(key, {})[rank] = retained\n        ranks.append(dict(rank=rank, kernel_details=detail, metadata={k:v for k,v in metadata.items() if k not in ("headers","loaded_communication_libraries")},\n                          observed_exp_calls=observed_exp_calls, observed_allreduce_calls=observed_allreduce_calls,\n                          clock_alignment=json.loads((directory / "clock_alignment.json").read_text())))\n    print(json.dumps(dict(ranks=ranks)))\ncollect()\n'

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
report=dict(status='PASS',revision=REV,ranks=64,submitted_per_rank=30,retained_per_rank=25,kernel_details=summary,metadata=metadata,end_to_end_latency=None,aiv_metadata='not collected; timer diagnostics disabled',correctness_reference='native MTE fused path, same inputs/weights, not independent mathematical reference',evidence_location=RUN)
(ROOT/'statistics-full.json').write_text(json.dumps(dict(report=report,rank_details=ranks),indent=2))
launch=json.loads((ROOT/'launch.json').read_text())
report['all_idle_at_launch']=all(x['all_idle'] for x in launch['occupancy'])
report['health_at_launch']=[dict(alias=x['alias'],devices=x.get('health',[])) for x in launch['occupancy']]
(ROOT/'statistics.json').write_text(json.dumps(report,indent=2))


previous=json.loads((Path.cwd()/'inline512-run01'/'statistics.json').read_text())
assert previous['revision']==REV
fields=('torch','torch_npu','runtime_root','communication_library_sha256','world_size','num_tokens','hidden','topk','intermediate_hidden','experts','shared_experts','routing','dispatch_urma_write','combine_urma','low_latency','timer_in_performance','padding_dtype','padding_shape','padding_calls','submitted_calls','discarded_calls','retained_calls')
assert all(metadata[k]==previous['metadata'][k] for k in fields)
assert len(summary)==len(previous['kernel_details'])==1
current=summary[0];old=previous['kernel_details'][0]
assert current['kernel_name']==old['kernel_name'] and current['task_type']==old['task_type']
comparison=dict(previous_timer_diagnostic_samples=previous['metadata']['timer_diagnostic_samples'],current_timer_diagnostic_samples=metadata['timer_diagnostic_samples'],previous_duration_us=old['pooled_duration_us'],current_duration_us=current['pooled_duration_us'],mean_change_percent=(current['pooled_duration_us']['mean']/old['pooled_duration_us']['mean']-1)*100,previous_slowest_rank_per_iteration_us=old['slowest_rank_per_iteration_us'],current_slowest_rank_per_iteration_us=current['slowest_rank_per_iteration_us'],scope='Two separate runs. Removed pre-window timer allocation, compilation and three instrumented diagnostic launches. torch_npu profiler retained. No causal or repeated-run significance claim.')
report['comparison']=comparison
import csv
out=Path(r'C:\Users\l00654177\Desktop\URMA技术报告\megamoe')/'ep64_bs256_bf76131_recheck'
out.mkdir(parents=True,exist_ok=True)
(out/'statistics.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
(out/'comparison.json').write_text(json.dumps(comparison,ensure_ascii=False,indent=2),encoding='utf-8')
with (out/'per_rank.csv').open('w',encoding='utf-8-sig',newline='') as stream:
 w=csv.writer(stream);w.writerow(['rank','metric','count','mean_us','median_us','min_us','max_us','p95_us','standard_deviation_us','cv_percent'])
 for row in current['per_rank']:
  for metric in ('duration_us','wait_us'):
   d=row[metric]
   if d:w.writerow([row['rank'],metric,d['count'],d['mean'],d['median'],d['min'],d['max'],d['p95'],d['standard_deviation'],d['coefficient_of_variation']*100])
with (out/'per_iteration.csv').open('w',encoding='utf-8-sig',newline='') as stream:
 w=csv.writer(stream);w.writerow(['iteration','count','mean_us','median_us','min_us','max_us','p95_us','standard_deviation_us','cv_percent'])
 for d in current['per_iteration']:w.writerow([d['iteration'],d['count'],d['mean'],d['median'],d['min'],d['max'],d['p95'],d['standard_deviation'],d['coefficient_of_variation']*100])
text='# EP64 BS=256 bf76131 原始版本复测\n\n'
text+='提交为 '+REV+'，64 卡正确性全部通过。V0、URMA Dispatch + Combine、LL，关闭 RMSNorm，balanced，384 routed expert、1 shared expert，H=5120，I=2304，TopK=6，每卡 BS=256。\n\n'
text+='移除 timer buffer、timer 开启版本的编译和 3 次 timer 诊断调用，性能调用 timer 关闭。保留 torch_npu profiler。输入、权重、对称缓冲区、JIT、ClockAlign 和正确性在窗口前完成。AllReduce 后一次同步，20 次 [20000,30000] BF16 exp，连续 30 次 MegaMoE，窗口内无额外同步、读回或辅助算子，最后一次提交后才停止 profiler。按原始 CSV 和 timeline 核对每卡 1 次 AllReduce、20 次 exp、每个内核名和 Task Type 30 次目标调用，保留后 25 次，共 1600 样本。\n\n'
text+='| 版本 | Mean µs | Median µs | Min µs | Max µs | P95 µs | 标准差 µs | CV % |\n| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |\n'
for label,d in [('前次基线，窗口前采 timer trace',old['pooled_duration_us']),('本次基线，全部 timer 诊断关闭',current['pooled_duration_us'])]:
 text+='| '+label+' | '+' | '.join(f"{d[k]:.6f}" for k in ('mean','median','min','max','p95','standard_deviation'))+f" | {d['coefficient_of_variation']*100:.6f} |\n"
text+=f"\n本次平均耗时变化 {comparison['mean_change_percent']:+.3f}%。两次独立运行不能据此证明 timer 诊断与变化的因果关系。统计为 {current['task_type']} kernel/task duration，wait 单列，未测端到端时延，不相加重叠任务。AIV_METADATA 未采集。标准差 ddof=1，P95 线性插值。\n\n"
text+=f"最快均值卡为 rank{current['fastest_mean_rank']}，最慢均值卡为 rank{current['slowest_mean_rank']}。逐卡和逐轮统计见 CSV，包身份、50 个头文件校验、通信库哈希和占用及健康记录见 statistics.json。正确性参考为同输入同权重的 native MTE 融合路径，并非独立数学参考。\n\n"
text+='原始记录在所有机器 '+RUN+'/results/rankNNNN。/dev/shm 重启后会丢失。扩展 SHA256 为 '+EXT+'。\n'
(out/'report.md').write_text(text,encoding='utf-8')
report['green_report_directory']=str(out)
(ROOT/'statistics.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
report['health_at_launch']=[dict(alias=x['alias'],query_successes=sum(d.get('exit')==0 for d in x['devices']),health_lines=sorted({line for d in x['devices'] for line in d.get('health_lines',[])})) for x in report['health_at_launch']]
print(json.dumps(report,ensure_ascii=False))
