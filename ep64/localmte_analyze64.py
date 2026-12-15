import concurrent.futures,hashlib,json,os,shlex,shutil,subprocess,time
from pathlib import Path
REV='d6992f370fd31989fb9dc2de271edc1418dbe4bd'
EXT='5267354de9635df0f8e447d4e6e78be864bad79567e108cf285d8a8c0945ad29'
RUN='/dev/shm/codex-megamoe-ep64-localmte-bs256-perf01'
ROOT=Path.cwd()/'localmte-perf01';assert (ROOT/'result.json').exists()
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
SSH=str(native) if native.is_file() else shutil.which('ssh')
HOSTS=['ep64-'+str(n) for n in range(57,65)]
def runtime(n):return '/dev/shm/codex-megamoe-ep64-localmte-bs256-20261215'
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



import contextlib,csv,io,runpy
previous_path=Path.cwd()/'bf76131-recheck01'/'statistics.json'
if not previous_path.exists():
 captured=io.StringIO()
 with contextlib.redirect_stdout(captured):runpy.run_path(str(Path(__file__).with_name('bf76131_recheck_analyze64.py')),run_name='__main__')
 (ROOT/'bf76131-analysis.stdout').write_text(captured.getvalue(),encoding='utf-8')
previous=json.loads(previous_path.read_text());assert previous['revision']=='bf7613129092225bb1c8fdd264b46621e502b9ce'
fields=('torch','torch_npu','runtime_root','communication_library_sha256','world_size','num_tokens','hidden','topk','intermediate_hidden','experts','shared_experts','routing','dispatch_urma_write','combine_urma','low_latency','timer_in_performance','timer_diagnostic_samples','padding_dtype','padding_shape','padding_calls','submitted_calls','discarded_calls','retained_calls','union_sync')
assert all(metadata[k]==previous['metadata'][k] for k in fields),'Comparison configuration mismatch'
assert len(summary)==len(previous['kernel_details'])==1
current=summary[0];old=previous['kernel_details'][0];assert current['task_type']==old['task_type']
comparison=dict(baseline_revision=previous['revision'],candidate_revision=REV,baseline_duration_us=old['pooled_duration_us'],candidate_duration_us=current['pooled_duration_us'],candidate_mean_change_percent=(current['pooled_duration_us']['mean']/old['pooled_duration_us']['mean']-1)*100,baseline_slowest_rank_per_iteration_us=old['slowest_rank_per_iteration_us'],candidate_slowest_rank_per_iteration_us=current['slowest_rank_per_iteration_us'],scope='Two independent EP64 BS256 runs with matched setup and capture, timer diagnostics disabled and ClockAlign enabled. Candidate changes same-host MTE read to MTE inbox send, selects first two remote packets, and submits all sends before receive/SwiGLU. No isolated-cause or repeated-run significance claim.')
report['comparison']=comparison
TRACE_CHECK=r"""
import json
from pathlib import Path
r=Path('/dev/shm/codex-megamoe-ep64-localmte-bs256-correctness02/results');rows=[]
for rank in range(NODE*8,(NODE+1)*8):
 d=r/f'rank{rank:04d}';m=json.loads((d/'metadata.json').read_text());c=json.loads((d/'correctness.json').read_text());v=json.loads((d/'trace-validation.json').read_text())
 assert m['revision']==REV and m['extension_sha256']==EXT
 assert c['status']==v['status']=='PASS' and len(c['tests'])==5 and len(v['samples'])==3
 for sample in v['samples']:
  assert sample['mte_chunks']==160 and sample['urma_chunks']==224 and sample['mte_barriers']==160
  assert sample['packet_identity_unique']
  assert all(x['first_recorded_receive_or_swiglu_start_us'] is None or x['first_recorded_receive_or_swiglu_start_us']+0.001>=x['last_send_end_us'] for x in sample['per_core_send_before_recorded_receive_and_swiglu'])
 rows.append(dict(rank=rank,correctness_cases=5,candidate_correctness_repeats_per_case=2,traces=3,mte_chunks_per_trace=160,urma_chunks_per_trace=224,send_order_pass=True))
print(json.dumps(dict(ranks=rows)))
"""
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:trace_hosts=list(pool.map(lambda n:remote(n,TRACE_CHECK,'trace-summary',60),range(57,65)))
trace_rows=[x for h in trace_hosts for x in h['ranks']];assert len(trace_rows)==64
report['independent_correctness_and_trace_validation']=dict(ranks=64,cases_per_rank=5,repeats_per_case=2,traces_per_rank=3,mte_chunks_per_rank_per_trace=160,urma_chunks_per_rank_per_trace=224,mte_barriers_per_rank_per_trace=160,all_send_order_checks_passed=True,trace_clock='rank-relative; no cross-rank time alignment in diagnostics',source='/dev/shm/codex-megamoe-ep64-localmte-bs256-correctness02/results')
out=Path(r'C:\Users\l00654177\Desktop\URMA技术报告\megamoe')/'ep64_bs256_d6992f3_localmte_sendfirst';out.mkdir(parents=True,exist_ok=True)
report['green_report_directory']=str(out)
(out/'statistics.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
(out/'comparison.json').write_text(json.dumps(comparison,ensure_ascii=False,indent=2),encoding='utf-8')
for name,data,key in [('per_rank.csv',current['per_rank'],'rank'),('per_iteration.csv',current['per_iteration'],'iteration')]:
 with (out/name).open('w',encoding='utf-8-sig',newline='') as stream:
  w=csv.writer(stream);w.writerow([key,'metric','count','mean_us','median_us','min_us','max_us','p95_us','standard_deviation_us','cv_percent'])
  for row in data:
   metrics=[(metric,row[metric]) for metric in ('duration_us','wait_us')] if key=='rank' else [('duration_us',row)]
   for metric,d in metrics:
    if d:w.writerow([row[key],metric,d['count'],d['mean'],d['median'],d['min'],d['max'],d['p95'],d['standard_deviation'],d['coefficient_of_variation']*100])
text='# EP64 BS=256 机内 MTE send 与先发送后接收验证\n\n'
text+='候选提交为 '+REV+'，对比提交为 '+previous['revision']+'。两版性能运行均为64卡正确性通过，8台退出码0。候选另有5组输入测试，包含256/255 tokens、多个seed、每组2次重复，共10次候选调用及3次独立timer调用，每卡均通过native参考对比。参考为同输入同权重的native MTE融合路径，并非独立数学参考。\n\n'
text+='候选机内8P包含自身全部以MTE send写入inbox，跨机每目标rank前两组非空chunk用MTE send、后续URMA。AIV1每core先提交自身全部发送，再处理Dispatch接收和SwiGLU。URMA Combine、V0、low-latency保持开启。通道创建、通道表与设备Jetty状态与bf76131原样一致。\n\n'
text+='H=5120，I=2304，TopK=6，384 routed expert、1 shared expert，balanced，每卡BS=256，关闭RMSNorm。H=5120时每token的5280B payload编码成11个512B单元，总5632B，包含352B flag。接收端逐字验证44个完整epoch字，再解码payload，保留旧epoch和部分flag到达时的等待。新增源端编码、inbox写入和接收端flag探测/解码开销，不能由路径名称预设加速。\n\n'
text+='初始化、输入权重、对称缓冲区、JIT、ClockAlign校准、正确性均在性能窗口之前完成。性能关闭全部timer诊断，保留ClockAlign和torch_npu profiler，AllReduce后一次同步，20次预分配[20000,30000] BF16 exp，再连续30次MegaMoE，窗口无额外同步、读回、逐次Event、辅助算子或测量buffer清零。最后一次提交后停止profiler。逐卡按原始CSV与timeline核对1次AllReduce、20次exp、每内核名和Task Type共30条，按时间保留后25条，总1600样本。未相加不同内核或重叠任务。标准差ddof=1，P95线性插值。\n\n'
text+='| 版本 | Mean µs | Median µs | Min µs | Max µs | P95 µs | 标准差 µs | CV % |\n| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |\n'
for label,d in [('bf76131复测',old['pooled_duration_us']),('d6992f3机内MTE send与先发后收',current['pooled_duration_us'])]:
 text+='| '+label+' | '+' | '.join(f"{d[k]:.6f}" for k in ('mean','median','min','max','p95','standard_deviation'))+f" | {d['coefficient_of_variation']*100:.6f} |\n"
text+=f"\n候选平均耗时变化 {comparison['candidate_mean_change_percent']:+.3f}%。两次独立运行，不作单项改动归因或多轮稳定性证明。统计为 {current['task_type']} kernel/task duration，wait单列，未测端到端时延。AIV_METADATA仅属于独立timer诊断，不计入性能duration。\n\n"
text+=f"最快均值为rank{current['fastest_mean_rank']}，最慢均值为rank{current['slowest_mean_rank']}。逐卡均值范围 {current['rank_means_us']['min']:.6f}–{current['rank_means_us']['max']:.6f} µs。逐轮最慢卡均值为 {current['slowest_rank_per_iteration_us']['mean']:.6f} µs。逐卡及逐轮数据见CSV。\n\n"
text+='独立trace每卡3份，确认每份160个MTE chunk、160次MTE barrier、224个URMA chunk，全部384个packet身份唯一。每个core的最后一次已记录发送完成点早于已记录的接收/SwiGLU起点。flags读取的入口顺序由代码中的发送完成guard约束，trace只验证已打点事件。诊断使用rank-relative时间，不用于跨卡绝对时间比较。\n\n'
text+='早期bea15bb全对端URMA版本通道初始化通过，但未完成候选数据路径正确性。已有失败包括候选内核之前的SIGTERM中断和ClockAlign校准失败，不能据此认定机内URMA故障。d6992f3恢复bf76131通道后通过本轮验证，属于简化对照。\n\n'
text+='8台均在全部64卡占用检查空闲后启动，健康信息单独记录，无设备独占锁，不停止其他负载或重置设备。包、通信库、50个头文件身份及启动前健康信息见statistics.json。源码归档SHA256为533fd184c6af57a173bb54b6f84b6986775a53fa4cc26c716d3954a12eac505e，运行包SHA256为aff92f65978a1878e6d30c851d9a89c63dbb6c96c3f3910063f387031490e24f，扩展SHA256为'+EXT+'。\n\n'
text+='原始性能记录位于全部机器 '+RUN+'/results/rankNNNN，独立trace位于 /dev/shm/codex-megamoe-ep64-localmte-bs256-correctness02/results/rankNNNN。/dev/shm重启后会丢失。\n'
(out/'report.md').write_text(text,encoding='utf-8')
(ROOT/'statistics.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
report['health_at_launch']=[dict(alias=x['alias'],query_successes=sum(d.get('exit')==0 for d in x['devices']),health_lines=sorted({line for d in x['devices'] for line in d.get('health_lines',[])})) for x in report['health_at_launch']]
print(json.dumps(report,ensure_ascii=False))
