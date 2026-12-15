import concurrent.futures,hashlib,json,os,shlex,shutil,subprocess,time
from pathlib import Path
REV='1c75d3dd434510aba0485ddefbd0690669162f96'
EXT=json.loads((Path.cwd()/'countmeta2-build/result.json').read_text())['extension_sha256']
RUN='/dev/shm/codex-megamoe-ep64-countmeta2-bs256-perf01'
ROOT=Path.cwd()/'countmeta2-perf01'
completion=json.loads((ROOT/'result.json').read_text());assert completion['status']=='PASS' and completion['revision']==REV
assert all(r['correctness']=='PASS' and r['metadata'] and r['profiler_csvs']==1 for h in completion['hosts'] for r in h['ranks'])
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
SSH=str(native) if native.is_file() else shutil.which('ssh')
HOSTS=['ep64-'+str(n) for n in range(57,65)]
def runtime(n):return '/dev/shm/codex-megamoe-ep64-countmeta2-bs256-20261215'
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


COLLECT='import csv,json,math,statistics,hashlib\nfrom pathlib import Path\ndef describe(values):\n    ordered = sorted(values)\n    position = (len(values) - 1) * .95\n    lo, hi = math.floor(position), math.ceil(position)\n    mean = statistics.mean(values)\n    deviation = statistics.stdev(values) if len(values) > 1 else 0\n    return dict(count=len(values), mean=mean, median=statistics.median(values),\n                min=min(values), max=max(values), p95=ordered[lo] + (ordered[hi] - ordered[lo]) * (position - lo),\n                standard_deviation=deviation, standard_deviation_ddof=1,\n                coefficient_of_variation=deviation / mean if mean else None)\n\n\ndef first(row, names, required=True):\n    for name in names:\n        if row.get(name, "").strip():\n            return row[name]\n    if required:\n        raise ValueError(f"Missing columns {names}; fields={list(row)}")\n    return None\n\n\ndef collect():\n    root=Path(RUN)/"results"\n    ranks=[]\n    grouped={}\n    for rank in range(NODE*8,(NODE+1)*8):\n        directory = root / f"rank{rank:04d}"\n        metadata = json.loads((directory / "metadata.json").read_text())\n        assert metadata[\'revision\']==REV and metadata[\'extension_sha256\']==EXT\n        assert metadata[\'num_tokens\']==256 and metadata[\'world_size\']==64\n        assert metadata[\'timer_diagnostic_samples\']==0 and metadata[\'timer_in_performance\'] is False\n        assert metadata[\'hidden\']==5120 and metadata[\'intermediate_hidden\']==2304 and metadata[\'topk\']==6\n        assert metadata[\'experts\']==384 and metadata[\'shared_experts\']==1 and metadata[\'routing\']==\'balanced\'\n        assert metadata[\'padding_dtype\']==\'bfloat16\' and metadata[\'padding_shape\']==[20000,30000]\n        assert metadata[\'padding_calls\']==20 and metadata[\'submitted_calls\']==30 and metadata[\'discarded_calls\']==5 and metadata[\'retained_calls\']==25\n        assert metadata[\'local_dispatch\']==\'all MTE inbox writes\' and metadata[\'remote_dispatch\']==\'first two packets MTE then URMA\'\n        assert metadata[\'dispatch_send_first\'] and metadata[\'dispatch_urma_write\'] and metadata[\'combine_urma\'] and metadata[\'low_latency\'] and metadata[\'union_sync\'] is None\n        assert not list(directory.glob(\'native-timer-*\'))\n        runtime=Path(metadata[\'extension\']).parents[2]\n        manifest=json.loads((runtime/\'manifest.json\').read_text())\n        assert metadata[\'headers\']==manifest[\'headers\']\n        correctness = json.loads((directory / "correctness.json").read_text())\n        assert correctness["status"] == "PASS"\n        candidates = sorted(directory.rglob("kernel_details*.csv"))\n        assert len(candidates) == 1, (rank, candidates)\n        timeline_path = candidates[0].with_name("trace_view.json")\n        timeline_data = json.loads(timeline_path.read_text())\n        events = timeline_data.get("traceEvents", []) if isinstance(timeline_data, dict) else timeline_data\n        observed_exp_calls = sum(event.get("ph") == "X" and event.get("name") == "aten::exp" for event in events)\n        observed_allreduce_calls = sum(event.get("ph") == "X" and event.get("name") == "c10d::allreduce_" for event in events)\n        assert observed_exp_calls == 20, (rank, observed_exp_calls)\n        assert observed_allreduce_calls == 1, (rank, observed_allreduce_calls)\n        timeline = {}\n        for event in events:\n            if event.get("ph") != "X" or "mega_moe_impl" not in event.get("name", ""):\n                continue\n            key = (event["name"], float(event["ts"]))\n            assert key not in timeline, (rank, "duplicate timeline kernel", key)\n            timeline[key] = event\n        records = {}\n        with candidates[0].open(encoding="utf-8-sig", newline="") as stream:\n            for row in csv.DictReader(stream):\n                matches = [row.get(k, "") for k in ("Name", "Kernel Name", "KernelName", "Type", "Op Name")\n                           if "mega_moe_impl" in row.get(k, "")]\n                if not matches:\n                    continue\n                name = matches[0]\n                start = float(first(row, ("Start Time(us)", "Task Start Time(us)")))\n                duration = float(first(row, ("Duration(us)", "Task Duration(us)")))\n                kind_source = "Task Type" if row.get("Task Type", "").strip() not in ("", "N/A") else "Accelerator Core"\n                kind = row.get(kind_source, "").strip()\n                if kind in ("", "N/A"):\n                    event = timeline[(name, start)]\n                    assert abs(duration - float(event["dur"])) <= .001, (rank, "duration mismatch", start)\n                    kind = event["args"]["Task Type"]\n                    assert kind not in ("", "N/A")\n                    kind_source = "trace_view.json args.Task Type; joined by kernel name and start time"\n                raw_wait = first(row, ("Wait Time(us)", "Task Wait Time(us)"), required=False)\n                wait = float(raw_wait) if raw_wait is not None else None\n                assert math.isfinite(duration) and duration >= 0\n                records.setdefault((name, kind, kind_source), []).append((start, duration, wait))\n        assert records, (rank, "no target kernel records")\n        detail = []\n        for key, rows in records.items():\n            rows.sort()\n            assert len(rows) == 30, (rank, key, len(rows))\n            retained = rows[5:]\n            durations = [r[1] for r in retained]\n            waits = [r[2] for r in retained]\n            detail.append(dict(kernel_name=key[0], task_type=key[1], task_type_source=key[2], submitted=30, retained=25,\n                               samples_us=durations, wait_samples_us=waits, raw_records=[dict(iteration=i+1,start_us=r[0],duration_us=r[1],wait_us=r[2],retained=i>=5) for i,r in enumerate(rows)], source_csv=str(candidates[0]), source_csv_sha256=hashlib.sha256(candidates[0].read_bytes()).hexdigest(), duration_us=describe(durations),\n                               wait_us=describe(waits) if all(v is not None for v in waits) else None))\n            grouped.setdefault(key, {})[rank] = retained\n        ranks.append(dict(rank=rank, kernel_details=detail, metadata={k:v for k,v in metadata.items() if k not in ("headers","loaded_communication_libraries")},\n                          observed_exp_calls=observed_exp_calls, observed_allreduce_calls=observed_allreduce_calls,\n                          clock_alignment=json.loads((directory / "clock_alignment.json").read_text())))\n    print(json.dumps(dict(ranks=ranks)))\ncollect()\n'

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
previous=json.loads((Path.cwd()/'localmte-perf01/statistics.json').read_text())
assert previous['revision']=='d6992f370fd31989fb9dc2de271edc1418dbe4bd'
fields=('torch','torch_npu','runtime_root','communication_library_sha256','world_size','num_tokens','hidden','topk','intermediate_hidden','experts','shared_experts','routing','dispatch_urma_write','combine_urma','low_latency','timer_in_performance','timer_diagnostic_samples','padding_dtype','padding_shape','padding_calls','submitted_calls','discarded_calls','retained_calls','union_sync','dispatch_send_first','local_dispatch','remote_dispatch')
assert all(metadata[k]==previous['metadata'][k] for k in fields),'Comparison configuration mismatch'
assert len(summary)==len(previous['kernel_details'])==1
current=summary[0];old=previous['kernel_details'][0];assert current['task_type']==old['task_type']
comparison=dict(baseline_revision=previous['revision'],candidate_revision=REV,baseline_duration_us=old['pooled_duration_us'],candidate_duration_us=current['pooled_duration_us'],candidate_mean_change_percent=(current['pooled_duration_us']['mean']/old['pooled_duration_us']['mean']-1)*100,baseline_slowest_rank_per_iteration_us=old['slowest_rank_per_iteration_us'],candidate_slowest_rank_per_iteration_us=current['slowest_rank_per_iteration_us'],scope='Separate matched EP64 BS256 captures, timer disabled; count/weight/return_base metadata derived on write receive. No isolated-cause or repeated-run significance claim.')
report['comparison']=comparison
correctness=json.loads((Path.cwd()/'countmeta2-correctness01/result.json').read_text())
aligned=json.loads((Path.cwd()/'countmeta2-alignedtimer01/aligned-timer-statistics.json').read_text())['report']
assert correctness['status']=='PASS' and correctness['revision']==REV
assert aligned['status']=='PASS' and aligned['revision']==REV and aligned['metadata_goal_met'] and aligned['aiv_metadata_us']['count']==6144
assert sum(len(h['ranks']) for h in correctness['hosts'])==64
assert all(r['correctness']=='PASS' and r['trace_validation']=='PASS' for h in correctness['hosts'] for r in h['ranks'])
report['metadata_acceptance']=dict(scope='Three isolated immediately ClockAlign-released timer captures per rank; separate from formal profiler window',sample_count=6144,threshold_mean_us=20,goal_met=True,aiv_metadata_us=aligned['aiv_metadata_us'],per_round=aligned['per_round'],trace_location=aligned['download']['destination'])
report['correctness_and_order_validation']=dict(ranks=64,cases_per_rank=8,repeats_per_case=2,unaligned_traces_per_rank=3,aligned_traces_per_rank=3,mte_packets_per_balanced_trace=160,urma_packets_per_balanced_trace=224,send_order_checks_passed=True,reference='Native MTE fused Dispatch + Combine; not an independent mathematical reference')
build=json.loads((Path.cwd()/'countmeta2-build/result.json').read_text());assert build['revision']==REV and build['extension_sha256']==EXT
report['package_identity']=build
captured=io.StringIO()
with contextlib.redirect_stdout(captured):runpy.run_path(str(Path(__file__).with_name('countmeta2_perf_download.py')),run_name='__main__')
(ROOT/'raw-download.stdout').write_text(captured.getvalue(),encoding='utf-8')
download=json.loads((ROOT/'raw-download.json').read_text());assert download['status']=='PASS' and download['all_sha256_verified']
out=Path(download['destination']);report['raw_profiler_download']=download;report['green_report_directory']=str(out)
for name,data,key in [('per_rank.csv',current['per_rank'],'rank'),('per_iteration.csv',current['per_iteration'],'iteration')]:
 with (out/name).open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.writer(f);w.writerow([key,'metric','count','mean_us','median_us','min_us','max_us','p95_us','standard_deviation_us','cv_percent'])
  for row in data:
   metrics=[(metric,row[metric]) for metric in ('duration_us','wait_us')] if key=='rank' else [('duration_us',row)]
   for metric,d in metrics:
    if d:w.writerow([row[key],metric,d['count'],d['mean'],d['median'],d['min'],d['max'],d['p95'],d['standard_deviation'],None if d['coefficient_of_variation'] is None else d['coefficient_of_variation']*100])
text='# EP64 BS256 write Dispatch count metadata 验证\n\n'
text+='候选 '+REV+'，基线 '+previous['revision']+'。H5120、I2304、TopK6、384 routed experts、1 shared expert、balanced、V0、low_latency、URMA Combine。机内全部 MTE send，跨机每目标前两 packet MTE、后续 URMA；先发送后接收，保留完整 epoch/data-as-flag。\n\n'
text+='接收侧以 source×local expert count、weight、每来源 return_base 推导接收与 Combine 偏移；保留发送侧分组、token 回传映射和各阶段同步。每卡8组 token/seed/routing 输入，每组2次，通过同输入同权重 native MTE融合参考；参考非独立数学实现。均衡 trace 每卡每轮160个MTE、224个URMA，384个packet身份唯一，逐core发送顺序检查通过。\n\n'
text+='Metadata验收为3轮×64卡×32 AIV0，共6144样本。每轮紧邻内核的before_launch回调执行ClockAlign，timer在放行前清零，全部采完后读回和导出。均值 '+str(aligned['aiv_metadata_us']['mean'])+' µs，P95 '+str(aligned['aiv_metadata_us']['p95'])+' µs，最大值 '+str(aligned['aiv_metadata_us']['max'])+' µs，均值<20 µs通过。逐卡、逐轮与原始JSON见 '+aligned['download']['destination']+'。校准放行误差和拟合误差界单列，不能忽略。\n\n'
text+='正式性能timer关闭。初始化、权重、对称buffer、JIT、预热和正确性均在窗口之前完成。AllReduce→一次同步→20次预分配[20000,30000] BF16 exp→连续30次MegaMoE，窗口内无额外辅助算子、同步、读回或buffer清零。提交最后一次后停止profiler。逐卡原始CSV和timeline验证1次AllReduce、20次exp及每内核名/Task Type的30条目标记录，按时间取后25条，共1600样本。不同内核与重叠任务不相加，标准差ddof=1，P95线性插值；kernel/task duration与wait分开，不测端到端。\n\n'
text+='| 版本 | Mean µs | Median µs | Min µs | Max µs | P95 µs | 标准差 µs | CV % |\n| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |\n'
for label,d in [('d6992f3',old['pooled_duration_us']),('count metadata',current['pooled_duration_us'])]:text+='| '+label+' | '+' | '.join(f'{d[k]:.6f}' for k in ('mean','median','min','max','p95','standard_deviation'))+f" | {d['coefficient_of_variation']*100:.6f} |\n"
text+=f"\n平均变化 {comparison['candidate_mean_change_percent']:+.3f}%。两次独立运行，不作单一改动归因或重复实验显著性结论。最快均值rank {current['fastest_mean_rank']}，最慢均值rank {current['slowest_mean_rank']}，逐轮最慢卡均值 {current['slowest_rank_per_iteration_us']['mean']:.6f} µs。\n\n"
text+='原始CSV、trace_view、metadata与clock/correctness回执已下载到raw-profiler，SHA256见profiler-manifest.json。statistics-full.json保留全部30条选中记录及筛选标记。逐卡与逐轮duration/wait见CSV。所有卡空闲才启动，健康信息单独记录；无设备独占锁，不停止其他负载或重置设备。\n'
(out/'report.md').write_text(text,encoding='utf-8')
for path in (ROOT/'statistics.json',out/'statistics.json'):path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
(out/'statistics-full.json').write_text(json.dumps(dict(report=report,rank_details=ranks),ensure_ascii=False,indent=2),encoding='utf-8')
compact={k:v for k,v in report.items() if k not in ('health_at_launch',)}
compact['health_at_launch']=[dict(alias=x['alias'],query_successes=sum(d.get('exit')==0 for d in x['devices']),health_lines=sorted({line for d in x['devices'] for line in d.get('health_lines',[])})) for x in report['health_at_launch']]
print(json.dumps(compact,ensure_ascii=False))
