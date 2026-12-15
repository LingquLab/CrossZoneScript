import concurrent.futures,hashlib,json,os,shlex,shutil,subprocess,time
from pathlib import Path
REV='bea15bb9341cda88e177afe42da6c649d3a7a3ea'
EXT='f6ca4a1054c6c968413e3e5c24fbd69370837b210a08fdfc09721cfd4aba5d0d'
RUN='/dev/shm/codex-megamoe-ep64-sendfirst-bs256-perf01'
ROOT=Path.cwd()/'sendfirst-perf01';assert (ROOT/'result.json').exists()
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
SSH=str(native) if native.is_file() else shutil.which('ssh')
HOSTS=['ep64-'+str(n) for n in range(57,65)]
def runtime(n):return '/dev/shm/codex-megamoe-ep64-sendfirst-bs256-20261215'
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



import csv
assert json.loads((ROOT/'result.json').read_text())['status']=='PASS'
assert report['all_idle_at_launch']
assert len(summary)==1
current=summary[0]
fields=('torch','torch_npu','runtime_root','communication_library_sha256','world_size','num_tokens','hidden','topk','intermediate_hidden','experts','shared_experts','routing','dispatch_urma_write','combine_urma','low_latency','timer_in_performance','timer_diagnostic_samples','padding_dtype','padding_shape','padding_calls','submitted_calls','discarded_calls','retained_calls','union_sync','clock_alignment_scope','clock_warmup')
controls=[]
for folder,revision,label in [('bf76131-recheck01','bf7613129092225bb1c8fdd264b46621e502b9ce','bf76131'),('localmte-perf01','d6992f370fd31989fb9dc2de271edc1418dbe4bd','local MTE send')]:
 previous=json.loads((Path.cwd()/folder/'statistics.json').read_text())
 assert previous['status']=='PASS' and previous['revision']==revision
 assert all(metadata[k]==previous['metadata'][k] for k in fields),('Comparison configuration mismatch',label)
 assert len(previous['kernel_details'])==1
 old=previous['kernel_details'][0];assert current['task_type']==old['task_type']
 controls.append(dict(label=label,revision=revision,duration_us=old['pooled_duration_us'],slowest_rank_per_iteration_us=old['slowest_rank_per_iteration_us'],candidate_mean_change_percent=(current['pooled_duration_us']['mean']/old['pooled_duration_us']['mean']-1)*100))
comparison=dict(candidate_revision=REV,candidate_duration_us=current['pooled_duration_us'],candidate_slowest_rank_per_iteration_us=current['slowest_rank_per_iteration_us'],controls=controls,scope='Separate EP64 BS256 runs with matched preparation and capture; timer diagnostics disabled and ClockAlign enabled. No repeated-run significance or isolated-cause claim. The local-MTE control also differs in channel creation and device channel-table/state layout.')
report['comparison']=comparison
CHECK=r'''
import json
from pathlib import Path
r=Path('/dev/shm/codex-megamoe-ep64-sendfirst-bs256-correctness01/results');rows=[]
for rank in range(NODE*8,(NODE+1)*8):
 d=r/f'rank{rank:04d}';m=json.loads((d/'metadata.json').read_text());c=json.loads((d/'correctness.json').read_text());v=json.loads((d/'trace-validation.json').read_text())
 assert m['revision']==REV and m['extension_sha256']==EXT
 assert c['status']==v['status']=='PASS' and len(c['tests'])==5 and len(v['samples'])==3
 assert all(t['status']=='PASS' and t['repeats']==2 for t in c['tests'])
 for sample in v['samples']:
  assert sample['mte_chunks']==sample['mte_barriers']==132 and sample['urma_chunks']==252
  assert sample['packet_identity_unique'] and sample['mte_rows']==528 and sample['urma_rows']==1008
  assert len(sample['per_core_send_before_recorded_receive_and_swiglu'])==32
  assert all(x['first_recorded_receive_or_swiglu_start_us'] is None or x['first_recorded_receive_or_swiglu_start_us']+0.001>=x['last_send_end_us'] for x in sample['per_core_send_before_recorded_receive_and_swiglu'])
 d=Path(RUN)/'results'/f'rank{rank:04d}'
 clock=json.loads((d/'clock_validation.json').read_text());assert len(clock)==3
 alignment=json.loads((d/'clock_alignment.json').read_text())
 for check in clock+[alignment]:
  assert all(k in check for k in ('reference_cycle','offset_cycles','error_bound_cycles','tick_cycles','release_cycle','release_skew_cycles'))
  assert check['release_cycle']>=check['reference_cycle']>0 and check['error_bound_cycles']>=0 and check['release_skew_cycles']>=0
 rows.append(dict(rank=rank,clock_checks=3,performance_alignment=alignment))
print(json.dumps(dict(ranks=rows)))
'''
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:checks=list(pool.map(lambda n:remote(n,CHECK,'trace-clock-validation',120),range(57,65)))
checked=sorted([x for h in checks for x in h['ranks']],key=lambda r:r['rank']);assert [x['rank'] for x in checked]==list(range(64))
assert len({x['performance_alignment']['reference_cycle'] for x in checked})==1
assert len({x['performance_alignment']['release_skew_cycles'] for x in checked})==1
report['clock_validation']=dict(ranks=64,standard_validations_per_rank=3,performance_window_alignment_pass=True,release_skew_cycles=checked[0]['performance_alignment']['release_skew_cycles'])
report['independent_correctness_and_trace_validation']=dict(ranks=64,cases_per_rank=5,repeats_per_case=2,traces_per_rank=3,mte_chunks_per_rank_per_trace=132,urma_chunks_per_rank_per_trace=252,mte_barriers_per_rank_per_trace=132,all_send_order_checks_passed=True,trace_clock='rank-relative; no cross-rank time alignment in diagnostics',source='/dev/shm/codex-megamoe-ep64-sendfirst-bs256-correctness01/results')
report['package_identity']=dict(source_archive_sha256='fab222248df07cdc0b29d0b9f241599297b40bb3ba1c049af4d4cabd9bfe42d7',runtime_archive_sha256='0a20ae419ca51d466cf7d41c035cb50e13ca634c4b214745565102c9d4af5495',extension_sha256=EXT,headers_verified_against_runtime_manifest=True)
out=Path(r'C:\Users\l00654177\Desktop\URMA技术报告\megamoe')/'ep64_bs256_bea15bb_allpeer_sendfirst';out.mkdir(parents=True,exist_ok=True)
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
text='# EP64 BS256 全对端 URMA Dispatch 发送优先验证\n\n'
text+='候选提交 '+REV+'。8台退出码0，64卡性能预检正确性通过。另有5组256/255 tokens及多个seed，每组2次重复，全部64卡通过native MTE Dispatch + Combine同输入同权重对比。参考并非独立数学参考。\n\n'
text+='每个非自身rank，含同机7个rank，前两组非空chunk用MTE send，后续URMA；自身全部MTE写inbox。每个AIV1先提交自己负责的全部发送，再处理Dispatch接收与SwiGLU。每卡3份独立trace均为132次MTE、132次MTE barrier、252次URMA，384个packet身份唯一，32个core顺序检查通过。trace使用rank-relative时间，flags读取入口由代码guard约束，trace顺序仅覆盖已打点事件。URMA发送事件表示任务提交，不表示对端已收到。\n\n'
text+='H5120、I2304、TopK6、384 routed experts、1 shared expert，balanced，V0、low-latency开启、RMSNorm关闭、URMA Combine开启。每token5280B payload编码成5632B，含352B inline flags，接收端检查44个完整epoch字后解码。\n\n'
text+='准备、JIT、缓冲区、预热、正确性及ClockAlign校准在窗口外。ClockAlign标准验证3次及性能放行均通过；timer及timer诊断关闭。torch_npu profiler窗口内为1次AllReduce、1次同步、20次预分配[20000,30000] BF16 exp、连续30次MegaMoE，提交窗口无额外同步或辅助算子。原始kernel/task CSV按内核名和Task Type、起始时间排序，确认每卡30次，丢弃前5次、保留25次，共1600样本。标准差ddof=1，P95线性插值。\n\n'
text+='| 版本 | Mean µs | Median µs | Min µs | Max µs | P95 µs | 标准差 µs | CV % |\n| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |\n'
for label,d in [(x['label'],x['duration_us']) for x in controls]+[('bea15bb全对端URMA',current['pooled_duration_us'])]:
 text+='| '+label+' | '+' | '.join(f'{d[k]:.6f}' for k in ('mean','median','min','max','p95','standard_deviation'))+f" | {d['coefficient_of_variation']*100:.6f} |\n"
text+='\n'+''.join(f"候选相对 {x['label']} 平均耗时变化 {x['candidate_mean_change_percent']:+.3f}%。\n" for x in controls)+'\n'
text+='以上为独立运行结果，不证明多轮稳定性或单项改动的因果贡献。机内MTE对照与本版还存在通道建立及设备通道表/状态布局差异。统计为kernel/task duration，wait单列，未测端到端时延。AIV_METADATA属于独立timer诊断，不计入性能duration。\n\n'
text+=f"最快均值rank{current['fastest_mean_rank']}，最慢rank{current['slowest_mean_rank']}，逐卡均值范围{current['rank_means_us']['min']:.6f}–{current['rank_means_us']['max']:.6f} µs，逐轮最慢卡均值{current['slowest_rank_per_iteration_us']['mean']:.6f} µs。逐卡及逐轮数据见CSV。\n\n"
text+='此前SIGTERM中断和ClockAlign失败的原因仍未确定。本轮完整正确性、trace及启用ClockAlign的性能采集通过，现有证据不支持把此前失败归因为机内URMA数据路径故障。\n\n'
text+='启动前64卡全部空闲，健康信息单独记录，不停止其他负载或重置设备。包、头文件、通信库身份及健康信息见statistics.json。原始性能文件位于 '+RUN+'/results/rankNNNN，独立trace位于 /dev/shm/codex-megamoe-ep64-sendfirst-bs256-correctness01/results/rankNNNN。/dev/shm证据重启后会丢失。\n'
(out/'report.md').write_text(text,encoding='utf-8')
(ROOT/'statistics.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
report['health_at_launch']=[dict(alias=x['alias'],query_successes=sum(d.get('exit')==0 for d in x['devices']),health_lines=sorted({line for d in x['devices'] for line in d.get('health_lines',[])})) for x in report['health_at_launch']]
print(json.dumps(report,ensure_ascii=False))
