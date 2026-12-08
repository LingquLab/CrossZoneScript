"""Archive only saved evidence; three accepted corrected-token-size pilot rows."""
import csv,hashlib,json,time,zipfile
from pathlib import Path
root=Path('/root/deepep-build-validation/ubx-ep16-urma-topology-validation-2130f90-host81-v1')
pilot=root/'rank0-token-size-pilot-1796693668964042025'
tail=root/'rank0-token-size-tail-1796694086364930981'
d=json.loads((pilot/'pilot.json').read_text());assert d['status']=='FAILED' and len(d['results'])==3
rows=d['results'];assert {(x['mode'],x['bs'],x['transport']) for x in rows}=={('fanout_1',8,'urma'),('fanout_1',8,'mte'),('fanout_1',512,'urma')}
export=root/('partial-green-export-'+str(time.time_ns()));export.mkdir()
fields=['mode','targets','transport','tokens_per_target','token_bytes','packets_per_target','bytes_per_target','total_sender_bytes','sender_mean_us','sender_p50_us','sender_p99_us','sender_GBps','end_to_end_mean_us','end_to_end_p50_us','end_to_end_p99_us','end_to_end_GBps']
values=[]
for row in rows:
 assert row['status']=='PASS' and row['payload_semantics']=='one_packet_per_token' and row['token_bytes']==16384
 assert row['num_chunks']==row['bs'] and row['peer_payload_bytes']==row['bs']*16384
 a=row['sender_metrics'];b=row['end_to_end_metrics']
 values.append([row['mode'],len(row['receiver_ranks']),row['transport'],row['bs'],row['token_bytes'],row['num_chunks'],row['peer_payload_bytes'],a['total_tx_bytes'],a['slowest_mean_us'],a['p50_us'],a['slowest_p99_us'],a['effective_total_gbps'],b['slowest_mean_us'],b['p50_us'],b['slowest_p99_us'],b['effective_total_gbps']])
with (export/'accepted-3-cases.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(fields);w.writerows(values)
with (export/'accepted-samples.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(['mode','transport','tokens_per_target','token_bytes','iteration','sender_us','end_to_end_us'])
 for row in rows:
  for i,v in enumerate(row['end_to_end_samples_us']):w.writerow([row['mode'],row['transport'],row['bs'],row['token_bytes'],i,row['per_rank_cycles_us'][0][i],v])
report='''# 修正token大小口径：仅3项已通过，非完整矩阵

源码2130f9039c1fb837110c0ff2d116e79e4c0c91ca，.81/CANN9.3.0。每token16384B，每个目标各收完整token数，每token一包；3目标为rank4/8/12，发送方仅rank0。512token时每目标8MiB，rank0合计24MiB。下列仅列已通过的3项pilot，warmup2/iters10，不能当作完整168项正式测试。

| 每目标token数 | 传输 | 每tokenKiB | 目标数 | Meanµs | P50µs | P99µs | 总发送GB/s |
|---|---|---:|---:|---:|---:|---:|---:|
'''
for v in values:report+='| '+' | '.join(str(x) for x in (v[3],v[2],16,v[1],v[12],v[13],v[14],v[15]))+' |\n'
report+='''
512token MTE第一次因graph后续轮次迟到被拒绝，第二次因rank5时钟模型holdout失败被拒绝，均未纳入有效CSV。两次结束及最近只读查询显示16卡被占用；不能仅凭此确定校时失败根因。未杀占用进程，等待稳定空闲再继续，时钟门限未放宽。

raw目录保留两个失败运行的完整回执、已有结果和日志，便于区分已通过与被拒绝数据。目录状态为PARTIAL_VALIDATED_3，不是PASS_FULL。此前D盘rank0-fanout-86d7606采用固定7168B/token切块，口径不同，已另加CORRECTION说明。
'''
(export/'REPORT.md').write_text(report,encoding='utf-8-sig')
files={p.name:p for p in export.iterdir()}
for label,run in [('pilot',pilot),('tail',tail)]:
 for name in ('receipt.json','pilot.json','pilot.log','tail_mte512.json','tail_mte512.log'):
  path=run/name
  if path.is_file():files['raw/'+label+'-'+name]=path
files['raw/rank5-model-failure.json']=tail/'clock/mode16-bs512-t1-qp1-packet16384/rank_005.json'
def digest(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
manifest=dict(status='PARTIAL_VALIDATED_3',revision='2130f9039c1fb837110c0ff2d116e79e4c0c91ca',accepted_cases=3,files=[dict(file=n,bytes=p.stat().st_size,sha256=digest(p)) for n,p in files.items()])
(export/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8');files['manifest.json']=export/'manifest.json'
archive=export/'archive.zip'
with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_DEFLATED) as z:
 for name,path in files.items():z.write(path,name)
print(json.dumps(dict(status='PACKAGED_PARTIAL',archive=str(archive),sha256=digest(archive),bytes=archive.stat().st_size,accepted_cases=3),separators=(',',':')))
