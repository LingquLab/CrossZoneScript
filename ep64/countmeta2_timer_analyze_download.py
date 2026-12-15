"""Download completed aligned traces and summarize instrumented diagnostics."""
import contextlib,csv,hashlib,io,json,math,runpy,statistics
from pathlib import Path
ROOT=Path.cwd();STATE=ROOT/'countmeta2-alignedtimer01';assert json.loads((STATE/'result.json').read_text())['status']=='PASS'
captured=io.StringIO()
with contextlib.redirect_stdout(captured):runpy.run_path(str(Path(__file__).with_name('countmeta2_timer_download.py')),run_name='__main__')
(STATE/'download.stdout').write_text(captured.getvalue(),encoding='utf-8')
download=json.loads((ROOT/'countmeta2-alignedtimer01-download/result.json').read_text(encoding='utf-8'));assert download['status']=='PASS' and download['all_sha256_verified']
DEST=Path(download['destination']);manifest=json.loads((DEST/'timer-manifest.json').read_text(encoding='utf-8'));assert len(manifest['files'])==192
REV='1c75d3dd434510aba0485ddefbd0690669162f96';assert manifest['revision']==REV

def describe(values):
 v=sorted(values);mean=statistics.mean(v);sd=statistics.stdev(v) if len(v)>1 else 0;q=(len(v)-1)*.95;i=math.floor(q);j=math.ceil(q)
 return dict(count=len(v),mean=mean,median=statistics.median(v),min=v[0],max=v[-1],p95=v[i]+(v[j]-v[i])*(q-i),standard_deviation=sd,standard_deviation_ddof=1,coefficient_of_variation=sd/mean if mean else None)
rows=[];metadata_rows=[]
for f in manifest['files']:
 p=DEST/f['path'];raw=p.read_bytes();assert hashlib.sha256(raw).hexdigest()==f['sha256'];trace=json.loads(raw);events=trace['traceEvents'];m=trace['metadata'];a=m['clock_alignment'];assert a and m['clock']=='rank0-calibrated' and m['timer_protocol']==11
 rank=f['rank'];sample=f['sample'];assert all(e.get('pid')==rank for e in events)
 md=[e for e in events if e.get('name')=='AIV_METADATA' and e.get('ph')=='X'];assert len(md)==32
 markers=[e for e in events if e.get('name')=='KERNEL_TIMING'];assert len(markers)==64
 mt=[e for e in events if e.get('ph')=='X' and e.get('name','').startswith('AIV_DISPATCH_MTE_TOKEN_SEND_')]
 ur=[e for e in events if e.get('ph')=='X' and e.get('name','').startswith('AIV_DISPATCH_WRITE_ISSUE_')]
 bars=[e for e in events if e.get('ph')=='X' and e.get('name','').startswith('AIV_DISPATCH_MTE_BARRIER_')]
 assert len(mt)==len(bars)==160 and len(ur)==224
 assert len({(e['args']['peer'],e['args']['expert'],e['args']['chunk']) for e in mt+ur})==384
 for core in range(32):
  sends=[e for e in bars+ur if e['tid']//6==core];last=max(e['ts']+e['dur'] for e in sends)
  receive=[e for e in events if e.get('ph')=='X' and e.get('tid',-1)//6==core and e.get('name','').startswith(('AIV_DISPATCH_WAIT_','AIV_DISPATCH_BLOCK_','AIV_SWIGLU_TILE_','AIV_SHARED_SWIGLU_TILE_'))]
  assert not receive or min(e['ts'] for e in receive)+.001>=last
 for e in md:metadata_rows.append(dict(rank=rank,sample=sample,core=e['tid']//6,start_us=e['ts'],end_us=e['ts']+e['dur'],duration_us=e['dur']))
 rows.append(dict(rank=rank,sample=sample,kernel_span_us=m['kernel_span_us'],metadata_duration_us=describe([e['dur'] for e in md]),visible_lane_start_us=min(e['ts'] for e in markers),visible_lane_last_start_us=max(e['ts'] for e in markers),metadata_latest_end_us=max(e['ts']+e['dur'] for e in md),reference_cycle=a['reference_cycle'],release_cycle=a['release_cycle'],release_skew_cycles=a['release_skew_cycles'],error_bound_cycles=a['error_bound_cycles']))
rounds=[]
for s in range(3):
 r=[x for x in rows if x['sample']==s];assert len(r)==64 and len({x['reference_cycle'] for x in r})==1 and len({x['release_skew_cycles'] for x in r})==1
 assert max(x['release_cycle'] for x in r)-min(x['release_cycle'] for x in r)==r[0]['release_skew_cycles']
 rounds.append(dict(sample=s,kernel_span_us=describe([x['kernel_span_us'] for x in r]),metadata_duration_us=describe([x['duration_us'] for x in metadata_rows if x['sample']==s]),visible_lane_first_start_skew_us=max(x['visible_lane_start_us'] for x in r)-min(x['visible_lane_start_us'] for x in r),calibrated_release_skew_cycles=r[0]['release_skew_cycles'],max_calibration_error_bound_us=max(x['error_bound_cycles'] for x in r)/1000))
means={rank:statistics.mean(x['kernel_span_us'] for x in rows if x['rank']==rank) for rank in range(64)}
report=dict(status='PASS',revision=REV,scope='Three isolated ClockAlign-released instrumented kernels per rank; timer readback/export after all three. Diagnostic trace spans, not profiler task duration, wait time or end-to-end latency.',ranks=64,traces=192,timer_enabled=True,clock_align_enabled=True,kernel_span_us=describe([x['kernel_span_us'] for x in rows]),aiv_metadata_us=describe([x['duration_us'] for x in metadata_rows]),rank_kernel_means_us=describe(list(means.values())),fastest_mean_rank=min(means,key=means.get),slowest_mean_rank=max(means,key=means.get),per_round=rounds,mte_chunks_per_trace=160,urma_chunks_per_trace=224,all_send_order_checks_passed=True,correctness='64 ranks, all three captured outputs checked against native MTE Dispatch + Combine; not an independent mathematical reference',clock_accuracy_note='Release skew is measured after fitted clock offsets. Calibration error bounds remain; visible kernel-lane start skew does not include the AIV1 kernel envelope hidden by the JSON exporter.',timer_zeroing='before ClockAlign callback/release',timer_readback_and_export='after all captures',performance_measurement=False,download=download)
report['metadata_goal_us']=20
report['metadata_goal_met']=len(metadata_rows)==6144 and report['aiv_metadata_us']['mean']<20
report['per_rank_metadata_us']=[dict(rank=rank,**describe([x['duration_us'] for x in metadata_rows if x['rank']==rank])) for rank in range(64)]
report['per_rank_per_round_metadata_us']=[dict(rank=rank,sample=sample,**describe([x['duration_us'] for x in metadata_rows if x['rank']==rank and x['sample']==sample])) for rank in range(64) for sample in range(3)]
with (DEST/'per_trace.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(['rank','sample','kernel_span_us','metadata_mean_us','metadata_min_us','metadata_max_us','visible_lane_first_start_us','calibration_error_bound_cycles'])
 for r in sorted(rows,key=lambda r:(r['sample'],r['rank'])):w.writerow([r['rank'],r['sample'],r['kernel_span_us'],r['metadata_duration_us']['mean'],r['metadata_duration_us']['min'],r['metadata_duration_us']['max'],r['visible_lane_start_us'],r['error_bound_cycles']])
with (DEST/'metadata_per_core.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(metadata_rows[0]));w.writeheader();w.writerows(metadata_rows)
(DEST/'statistics.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');(STATE/'aligned-timer-statistics.json').write_text(json.dumps(dict(report=report,per_trace=rows),ensure_ascii=False,indent=2),encoding='utf-8')
text='# EP64 BS256 count metadata ClockAlign + timer 诊断\n\n提交 '+REV+'。64卡、每卡3次独立插桩调用，192份trace全部正确性与发送顺序检查通过。160次MTE、224次URMA、160次MTE barrier/卡/轮。\n\n'
text+='每轮通过before_launch回调在JIT之后、timer清零之后立即执行ClockAlign校准与定时放行。三个timer和输出buffer预分配；全部采完后才做timer读回、正确性检查与JSON/CSV导出。\n\n'
text+='| 指标 | Count | Mean µs | Median µs | Min µs | Max µs | P95 µs | 标准差 µs | CV % |\n| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |\n'
for label,d in [('kernel span',report['kernel_span_us']),('AIV_METADATA',report['aiv_metadata_us'])]:text+='| '+label+' | '+str(d['count'])+' | '+' | '.join(f'{d[k]:.6f}' for k in ('mean','median','min','max','p95','standard_deviation'))+f" | {d['coefficient_of_variation']*100:.6f} |\n"
text+='\n每轮校准放行偏差与误差界见statistics.json。放行偏差是在拟合offset模型下计算，不能忽略校准误差界。JSON显示64个kernel计时标记，原始CSV包含96个lane；kernel_span来自全部96个lane的最早开始至最晚结束，未相加重叠区间。\n\n'
text+='这是开启timer的独立诊断调用，不能与timer关闭的连续提交性能混用；未测端到端时延。\n\n'
text+='验收：6144个 AIV_METADATA 样本池均值 <20 µs。实测 '+str(report['aiv_metadata_us']['mean'])+' µs，'+('通过' if report['metadata_goal_met'] else '未通过')+'。逐卡、逐轮及逐卡逐轮分布见statistics.json与metadata_per_core.csv。\n'
(DEST/'report.md').write_text(text,encoding='utf-8')
print(json.dumps({k:v for k,v in report.items() if k!='per_rank_per_round_metadata_us'},ensure_ascii=False))
assert report['metadata_goal_met'],'AIV_METADATA pooled mean must be below 20 us; retain results and optimize before rerun'
