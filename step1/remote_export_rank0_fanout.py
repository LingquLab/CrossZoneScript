"""Export immutable fanout results and diagnose slow samples; never rerun tests."""
import csv,hashlib,json,math,statistics,time,zipfile
from pathlib import Path
root=Path('/root/deepep-build-validation/ubx-ep16-urma-topology-validation-86d7606-host81-v1')
run=root/'rank0-fanout-tail-1796688340727224392'
index=json.loads((run/'result-index.json').read_text());receipt=json.loads((run/'receipt.json').read_text())
assert index['status']=='PASS' and receipt['status']=='PASS' and receipt['completed_cases']==168
assert index['revision']=='86d7606ccf4152fb51197a0a9afd760ccd982786'
rows=[];sources=[Path(p) for p in index['sources']]
for path in sources:
 d=json.loads(path.read_text());rows.extend(d['results'])
assert len(rows)==168 and len({(x['mode'],x['bs'],x['transport'],x['packet_bytes']) for x in rows})==168
rows.sort(key=lambda x:(x['packet_bytes'],int(x['mode'][-1]),x['transport'],x['bs']))
export=root/('green-export-fanout-'+str(time.time_ns()));export.mkdir()
def percentile(v,p):return sorted(v)[min(len(v)-1,math.ceil(len(v)*p)-1)]
stats=[]
for row in rows:
 assert row['status']=='PASS' and row['sender_rank']==0 and len(row['receiver_ranks'])==3*int(row['mode'][-1])
 assert len(row['clock_alignment_ranks'])==16 and all(not any(a['errors']) for a in row['clock_alignment_ranks'])
 for phase in ('first_validation_ranks','final_validation_ranks'):
  assert len(row[phase])==16 and all(v['mismatched_bytes']==0 and v['guard_mismatches']==0 for v in row[phase])
 samples=row['end_to_end_samples_us'];assert len(samples)==50
 mean=statistics.fmean(samples);median=statistics.median(samples);maximum=max(samples)
 stats.append(dict(packet_bytes=row['packet_bytes'],targets=len(row['receiver_ranks']),mode=row['mode'],transport=row['transport'],tokens=row['bs'],packets_per_peer=row['num_chunks'],peer_bytes=row['peer_payload_bytes'],total_bytes=row['peer_payload_bytes']*len(row['receiver_ranks']),sender_mean_us=row['sender_metrics']['slowest_mean_us'],receiver_max_mean_us=row['receiver_metrics']['slowest_mean_us'],end_to_end_mean_us=round(mean,3),median_us=round(median,3),p99_us=round(percentile(samples,.99),3),min_us=round(min(samples),3),max_us=round(maximum,3),max_to_median=round(maximum/median,3),end_to_end_GBps=row['end_to_end_metrics']['effective_total_gbps']))
with (export/'metrics-168-cases.csv').open('w',encoding='utf-8-sig',newline='') as f:
 writer=csv.DictWriter(f,fieldnames=list(stats[0]));writer.writeheader();writer.writerows(stats)
with (export/'mean-matrix.csv').open('w',encoding='utf-8-sig',newline='') as f:
 writer=csv.writer(f);writer.writerow(['packet_bytes','targets','transport','token8_us','token16_us','token32_us','token64_us','token128_us','token256_us','token512_us'])
 for packet in (4096,8192,16384):
  for targets in (3,6,9,12):
   for t in ('urma','mte'):
    selected={r['tokens']:r for r in stats if r['packet_bytes']==packet and r['targets']==targets and r['transport']==t}
    writer.writerow([packet,targets,t]+[selected[b]['end_to_end_mean_us'] for b in (8,16,32,64,128,256,512)])
sample_rows=0
with (export/'end-to-end-samples.csv').open('w',encoding='utf-8-sig',newline='') as f:
 writer=csv.writer(f);writer.writerow(['packet_bytes','targets','transport','tokens','iteration','end_to_end_us','sender_us'])
 for row in rows:
  for i,v in enumerate(row['end_to_end_samples_us']):writer.writerow([row['packet_bytes'],len(row['receiver_ranks']),row['transport'],row['bs'],i,v,row['per_rank_cycles_us'][0][i]]);sample_rows+=1
report='''# rank0跨三个远端4P组分块发送测试

源码86d7606ccf4152fb51197a0a9afd760ccd982786，.81/CANN9.3.0/frozen-A SHMEM。168项数据校验、QP独占、guard和时钟门控通过，warmup10/iters50。最大模型pair error界4799ns，最大活跃卡core0实际启动偏差4190ns；这些仍有模型不确定性，不能将其描述为物理零误差。测试前后16卡健康空闲，未终止占用进程。

仅rank0发送，三个远端4P组为{4,5,6,7}、{8,9,10,11}、{12,13,14,15}。每组各选前1/2/3/4卡，总目标3/6/9/12。每个peer独占一个发送AIV和物理QP索引，rank0分别用3/6/9/12个核；所有56核参加时钟等待。Runtime仍是16rank、32个配置QP索引、shared jetty开启。目标卡不回传payload，本轮不是all-to-all或多源incast。

每token7168B，每个目标各收token数*7168B，分块4/8/16KiB，尾包按实际长度。例如8token/16KiB为16+16+16+8KiB。URMA每包RO payload defer+SO signal submit（一个CQE），最后Quiet；MTE每包GM→UB→远端GM，执行原有逐包同步，再写32B信号。分块扫描同时改变每包提交、信号、CQE和同步次数，不能仅从总带宽推导物理链路上限。

计时复用仓内校时模型、三窗口holdout和graph wait，单次capture/replay，lead1s、interval20ms；每项记录实际enter/release与core0起止。下表为模型域rank0开始到所有参与卡最晚完成的Mean（µs）。sender Mean和receiver最大Mean独立保存在metrics CSV。

4KiB和8KiB各56项完成；16KiB前4项完成后，一次校时误差界5448ns被5000ns门限拒绝，结束时另有8卡被占用。保留116项已通过数据，只补余下52项，未放宽门限。失败源文件仅取results中的4项，失败采样不进入本表。
'''
for packet in (4096,8192,16384):
 report+='\n## '+str(packet//1024)+'KiB 分块\n\n| 目标卡数 | 传输 | 8token | 16token | 32token | 64token | 128token | 256token | 512token |\n|---|---|---:|---:|---:|---:|---:|---:|---:|\n'
 for targets in (3,6,9,12):
  for t in ('urma','mte'):
   selected={r['tokens']:r for r in stats if r['packet_bytes']==packet and r['targets']==targets and r['transport']==t}
   report+='| '+str(targets)+' | '+t.upper()+' | '+' | '.join(f"{selected[b]['end_to_end_mean_us']:.3f}" for b in (8,16,32,64,128,256,512))+' |\n'
report+='\n## 512token，16KiB分块\n\n| 目标数 | URMA Meanµs | MTE Meanµs | URMA GB/s | MTE GB/s |\n|---|---:|---:|---:|---:|\n'
for targets in (3,6,9,12):
 pair=[next(r for r in stats if r['packet_bytes']==16384 and r['targets']==targets and r['tokens']==512 and r['transport']==t) for t in ('urma','mte')]
 report+='| '+str(targets)+' | '+' | '.join(str(v) for v in (pair[0]['end_to_end_mean_us'],pair[1]['end_to_end_mean_us'],pair[0]['end_to_end_GBps'],pair[1]['end_to_end_GBps']))+' |\n'
anomalies=[r for r in stats if r['max_to_median']>=3]
report+='\n## 慢样本检查\n\n保留全部50次采样，不剔除、不用中位数替换原均值。以下列出max/median≥3的用例，作为检查线索；该阈值不是新的验收门限。启动对齐通过不代表运行期间没有调度、共享资源或提交路径抖动，不能仅凭这些记录确定根因。\n\n| 分块B | 目标数 | 传输 | token | Meanµs | medianµs | P99µs | max/median |\n|---|---:|---|---:|---:|---:|---:|---:|\n'
for r in anomalies:report+='| '+' | '.join(str(r[k]) for k in ('packet_bytes','targets','transport','tokens','end_to_end_mean_us','median_us','p99_us','max_to_median'))+' |\n'
report+='\n## 结论和限制\n\n增大分块明显降低当前逐包提交/同步模型的总时延。例如12目标、512token，URMA从4KiB的2127.524µs降至16KiB的600.416µs，MTE从4021.465µs降至1141.074µs。它说明分包与完成协议开销值得优化，不能证明单个Clos物理出口上限。不能把本轮单源fanout直接解释为此前12卡all-to-all拥塞，也不能将微基准结果直接替代生产Combine选型。\n\n所有端点、QP地址等私有队列信息不在本报告中；raw JSON保留周期、模型、wait记录和校验摘要。原文件按SHA256校验，来源见manifest。没有重新执行测试。\n'
(export/'REPORT.md').write_text(report,encoding='utf-8-sig')
files={p.name:p for p in export.iterdir()}
files.update({'raw/result-index.json':run/'result-index.json','raw/tail-receipt.json':run/'receipt.json'})
for i,path in enumerate(sources):files[f'raw/source{i+1}-{path.name}']=path
for path in (run/'tail_fanout1.log',run/'tail_fanout234.log'):files['raw/'+path.name]=path
old=sources[0].parent;files['raw/original-receipt.json']=old/'receipt.json';files['raw/rejected-packet16384.log']=old/'packet16384.log'
def digest(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for block in iter(lambda:f.read(1048576),b''):h.update(block)
 return h.hexdigest()
manifest=dict(revision=index['revision'],remote_run=str(run),cases=168,sample_rows=sample_rows,files=[dict(file=n,bytes=p.stat().st_size,sha256=digest(p)) for n,p in files.items()])
(export/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8');files['manifest.json']=export/'manifest.json'
archive=export/'archive.zip'
with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
 for name,path in files.items():z.write(path,name)
# Output aggregates only; all raw evidence remains green-local.
compact=[]
for r in anomalies[:8]:compact.append({k:r[k] for k in ('packet_bytes','targets','transport','tokens','end_to_end_mean_us','median_us','p99_us')})
print(json.dumps(dict(status='PACKAGED',archive=str(archive),sha256=digest(archive),bytes=archive.stat().st_size,cases=168,sample_rows=sample_rows,slow_sample_cases=len(anomalies),examples=compact),ensure_ascii=True,separators=(',',':')))
