"""生成共核比例扫描的中文规格、带宽和分核对比报告。"""
import hashlib,json,statistics
from pathlib import Path

def write_report(cases_file,destination,metadata):
 records=json.loads(Path(cases_file).read_text(encoding='utf-8'));assert len(records)==108
 assert all(r['status']=='PASS' for r in records)
 def values(m):
  bw=m['bandwidth_gb_s_per_rank'];return m['p50_us'],bw['clos']['p50'],bw['fullmesh']['p50'],bw['total']['p50']
 by={(r['config']['bs'],r['config']['row_bytes']):r for r in records}
 ratios=[values(r['metrics'])[3]/values(r['split_metrics'])[3] for r in records]
 wins=sum(x>1 for x in ratios)
 lines=['# POD94 共核 URMA/MEM 比例分流带宽报告','',f'- **运行**：`{metadata["run_id"]}`；**结果**：108/108 PASS，0 FAIL。',f'- **实现**：`shared-urma-mem-ring8`，31个共享worker，0个专用MEM worker，可执行文件名`python3`。',f'- **对照**：同条件分核MEM32结果；共核/分核总带宽比中位数 **{statistics.median(ratios):.4f}**，共核更快 {wins}/108 项。',f'- **资源**：实际NPU占用约 {sum(b.get("npu_window_seconds",0) for b in metadata["batches"]):.2f}s，释放后收集，清理已确认。','',
 '## 测试场景规格','',
 '| 规格项 | 设置 |','| --- | --- |',
 '| 拓扑 | 8机64卡，flat64，clos_fullmesh |','| 通信 | Dispatch WRITE、direct、expert_peer |','| Jetty | CLOS六口组16 + 两口组8；FullMesh保留原队列 |','| BS | 32 / 64 / 128 / 256 / 512 / 1024 token/rank |','| 行宽 | 5120 / 5280 / 10240 bytes |','| 比例 | MEM 0 / 20 / 40 / 60 / 80 / 100%，同时作用于CLOS和FullMesh |','| 测量 | 每项5轮热身 + 5轮测量；事件耗时取最慢rank，再取5轮中位数 |','| 带宽 | 每rank有效带宽（GB/s/rank）；CLOS、FullMesh使用同一轮kernel耗时 |','',
 '## 带宽扫描结果','', '单元格顺序：MEM比例 **0 / 20 / 40 / 60 / 80 / 100%**。带宽单位均为 **GB/s/rank**，耗时单位为 **μs**。','']
 for bs in (32,64,128,256,512,1024):
  lines += [f'### BS={bs}','','| 行宽（bytes） | 通信耗时P50（μs） | 总有效带宽（GB/s/rank） | CLOS带宽（GB/s/rank） | FullMesh带宽（GB/s/rank） | 本行最优MEM比例 |','| --- | --- | --- | --- | --- | --- |']
  for width in (5120,5280,10240):
   rows=[by[(bs,width)]]
   # six cases have same coordinate; sort by target ratio
   rows=sorted([r for r in records if r['config']['bs']==bs and r['config']['row_bytes']==width],key=lambda r:r['config']['mesh_transport'])
   order={f'all_mixed{x}':x for x in (20,40,60,80)};order.update({'all_urma':0,'all_mem':100});rows.sort(key=lambda r:order[r['config']['mesh_transport']])
   p50=[f'{values(r["metrics"])[0]:.2f}' for r in rows];total=[f'{values(r["metrics"])[3]:.2f}' for r in rows];clos=[f'{values(r["metrics"])[1]:.2f}' for r in rows];mesh=[f'{values(r["metrics"])[2]:.2f}' for r in rows]
   best=max(range(6),key=lambda i:values(rows[i]['metrics'])[3]);lines.append(f'| {width} | {" / ".join(p50)} | {" / ".join(total)} | {" / ".join(clos)} | {" / ".join(mesh)} | {(0,20,40,60,80,100)[best]}% |')
  lines.append('')
 lines += ['## 共核与分核对比','', '| 统计项 | 数值 |','| --- | ---: |',f'| 配对用例 | {len(ratios)} |',f'| 共核更快 | {wins} |',f'| 共核/分核带宽比最小值 | {min(ratios):.4f} |',f'| 共核/分核带宽比中位数 | {statistics.median(ratios):.4f} |',f'| 共核/分核带宽比最大值 | {max(ratios):.4f} |','',
 '共核模式让URMA和MEM任务共享原有31个worker；分核模式使用31个URMA worker加32个MEM worker。两者worker预算不同，带宽比用于描述当前实现和资源配置下的结果，不等同于纯硬件链路上限。','',
 '## 结果边界','', '- 本报告只统计108项比例扫描，不包含基础、分组或burst用例。','- `通信耗时P50`是时间，`总有效带宽`是按payload和最慢rank耗时计算的带宽，二者数值不能直接比较。','- 原始日志、逐用例JSON、分核对照和SHA256保存在同目录的`raw`、`archives`和`SOURCE_MANIFEST.json`。','']
 path=Path(destination);path.write_text('\n'.join(lines),encoding='utf-8')
 return dict(file=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),rows=108,shared_faster=wins,ratio_median=statistics.median(ratios))
