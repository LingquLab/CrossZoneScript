"""按用户简报样式写MEM32三场景对比：先列规格，再按BS并列耗时和带宽。"""
from collections import Counter
import hashlib
import json
from pathlib import Path
import statistics

from bandwidth_comparison import normalise,build_tables


def write_compact_report(cases_file,destination,metadata):
    records=json.loads(Path(cases_file).read_text(encoding='utf-8'))
    assert len(records)==312 and all(r['status']=='PASS' for r in records),'FRESH_COMPLETE_DISPATCH_REQUIRED'
    assert {r['measured_run_id'] for r in records}=={metadata['run_id']}
    assert {r['measured_deployment_id'] for r in records}=={metadata['deployment_id']}
    rows=normalise(records);tables,pairs=build_tables(rows)
    lookup={(r['phase'],r['bs'],r['row_bytes'],r['qps'],r['group_mode'],r['transport']):r for r in rows}
    def find(phase,bs,width,path,mode='flat64',qp='16:8'):
        return lookup.get((phase,bs,width,qp,mode,path))
    def cells(values,key,lower=False):
        measured=[r[key] for r in values if r is not None]
        best=(min if lower else max)(measured)
        return ' / '.join('—' if r is None else ('**'+f'{r[key]:.2f}'+'**' if r[key]==best else f'{r[key]:.2f}') for r in values)
    def table(headers,body):
        return ['| '+' | '.join(headers)+' |','| '+' | '.join('---' for _ in headers)+' |']+['| '+' | '.join(map(str,row))+' |' for row in body]+['']
    def specs(items):return table(['规格项','设置'],items)
    def pair_note(label):
        vals=[r['bandwidth_ratio'] for r in pairs if r['comparison']==label]
        assert vals
        return f'配对{len(vals)}组，带宽比最小/中位/最大={min(vals):.3f}/{statistics.median(vals):.3f}/{max(vals):.3f}，其中{sum(v>1 for v in vals)}组高于基线。'
    total_window=sum(b['npu_window_seconds'] for b in metadata['batches'])
    lines=['# POD94 Dispatch 带宽扫描对比报告（MEM32）','',
           f'- **测试运行**：`{metadata["run_id"]}`。',
           '- **结果**：312/312 PASS，0 FAIL；全部为本轮新测量，未沿用旧版8-worker结果；本轮不包含burst-ready。',
           '- **硬件与环境**：8机64卡A5 / Ascend950；独立32P使用其中4机32卡。CANN 9.3.0 B076，driver 26.3.0.b061 B223。',
           f'- **源码基线**：`{metadata["baseline_revision"]}`；MEM32另加本任务的32-worker、8槽流水修改，具体文件SHA256见 `SOURCE_MANIFEST.json`。',
           f'- **测量部署ID**：`{metadata["deployment_id"]}`。',
           '- **读表方式**：单元格按表前指定的方案顺序以 `/` 分隔；同行耗时最小值、带宽最大值加粗。`—`表示未定义的测试组合，不代表0带宽。',
           '- **单位与统计**：耗时列为通信耗时中位数P50（μs）；带宽列为每rank平均有效带宽（GB/s/rank），已经除以rank数量，不是集群总带宽。耗时与带宽各取5轮中位数，二者不能直接比较数值大小。表内比较均固定BS与行宽。','',
           '## 测试与统计口径','']
    lines+=specs([
        ('通信方向','Dispatch WRITE；源rank向目标expert推送，direct布局、scope=expert_peer，不使用Data-as-Flag。'),
        ('路由与BS','BS为每rank的token数；每rank生成6×BS条确定性路由，self peer流量不计入网络payload。'),
        ('行宽与数据','扫描5120、5280、10240 bytes。payload按确定性字节模式填充并逐字节等价校验，不运行量化或scale计算；行宽不能直接当作元素个数。'),
        ('Jetty / QP','8+8或16+8表示CLOS六口组/两口组的jetty数量，合计16或24；另有同节点FullMesh peer队列。不是每端口各8或16条。'),
        ('URMA发包','single builder、pack=1（单SGE）、batch=8（每批最多8个WQE），逐WQE请求完成通知。'),
        ('MEM实现','每rank配置32个AIV worker，按行均摊；每worker为8槽×11KiB UB循环缓冲。复用槽时等待MTE3，阶段结束排空；小工作量可能有空worker。'),
        ('核与通路','URMA队列和MEM任务由独立worker执行；混合比例改变时活跃worker数量也可能变化，不能当作等核预算的硬件极限比较。'),
        ('stage与节拍','本轮没有额外stage pause或ready节拍；不扫描wait、pack或合并stage。与10μs stage节拍参考报告属于不同实验。'),
        ('热身与采样','每项5轮热身＋5轮测量，源slot轮换；热身结束及最后一轮后校验接收payload，所有参与rank通过才采纳。'),
        ('计时范围','同stream ACL event包围通信kernel，包含kernel内WQE构造、传输与完成等待；不含communicator初始化、Host准备/上传、Host barrier、报告收集。'),
        ('通信耗时P50（μs）','每轮取全部rank中最大的event耗时，再对5轮取中位数。P50在这一列表示时间，不是带宽。'),
        ('每rank总有效带宽（GB/s/rank）','每轮先用全部rank实际传输总字节数除以该轮耗时，再除以rank数量；表中展示5轮带宽的中位数。总带宽包含CLOS＋FullMesh。'),
        ('同节点与跨节点带宽（GB/s/rank）','FullMesh为同节点平面，CLOS为跨节点平面。两者各自的字节数使用同一轮kernel耗时和rank数量计算；同一轮总带宽=跨节点带宽＋同节点带宽。逐平面结果见CSV。'),
        ('结果边界','不展示Act BW：本轮没有参考报告中的stage节拍窗口，也未定义可用于相减的活跃传输窗口。不同BS、行宽、world不可直接用带宽比代表同工作量加速。'),
    ])
    lines+=['## 1. 基础Dispatch带宽扫描','',
            '目的：在64P direct发送下，比较CLOS jetty数量，以及仅替换同节点FullMesh通路带来的变化。','']
    lines+=specs([('规模与拓扑','8机64卡，flat64，clos_fullmesh。'),
                  ('固定项','WRITE、single、pack=1、batch=8、5＋5轮；BS=32/64/128/256/512/1024，行宽=5120/5280/10240 bytes。'),
                  ('变量','Jetty=8+8 / 16+8；FullMesh=URMA / MEM。两列的CLOS始终走URMA。'),
                  ('数量','6 BS × 3行宽 × 2 Jetty × 2 FullMesh通路 = 72项。'),
                  ('单元格顺序','URMA / MEM，仅表示FullMesh通路。每rank总有效带宽包含CLOS＋FullMesh。')])
    for bs in (32,64,128,256,512,1024):
        lines += [f'### BS={bs}','']
        body=[]
        for width in (5120,5280,10240):
            for qp in ('8:8','16:8'):
                values=[find('base',bs,width,path,qp=qp) for path in ('urma','mem')]
                body.append([width,qp.replace(':','+'),cells(values,'p50_us',True),cells(values,'total_gb_s_per_card'),cells(values,'fullmesh_gb_s_per_card')])
        lines+=table(['行宽（字节）','队列配置（六口组＋两口组）','通信耗时P50（μs）[URMA/MEM]','每rank总有效带宽（GB/s/rank）[URMA/MEM]','每rank同节点带宽（GB/s/rank）[URMA/MEM]'],body)
    lines+=['**同条件比较**：','',
            '- Jetty 8+8，FullMesh MEM / URMA：'+pair_note('FullMesh_MTE_vs_URMA_QP8:8'),
            '- Jetty 16+8，FullMesh MEM / URMA：'+pair_note('FullMesh_MTE_vs_URMA_QP16:8'),
            '- FullMesh保持URMA，Jetty 16+8 / 8+8：'+pair_note('QP16_vs_QP8_mesh_urma'),
            '- FullMesh保持MEM，Jetty 16+8 / 8+8：'+pair_note('QP16_vs_QP8_mesh_mem'),'']
    lines+=['## 2. 分组发送的带宽','',
            '目的：比较独立32P、直接64P，以及64P内按32-rank分组的发送顺序；分别测试全URMA和全MEM。','']
    lines+=specs([('独立32P','4机32卡、world=32；仅rank0～31参与，路由按32P重新生成。'),
                  ('64P flat64','8机64卡、world=64，直接按64P任务表发送。'),
                  ('64P group32','同一个64P communicator按rank0～31、32～63划分两组；各worker先排空同组阶段，再处理跨组阶段。跨组流量仍存在，不是两个独立32P communicator。'),
                  ('通路','all_urma / all_mem：CLOS与FullMesh同时走URMA或同时走MEM。与第一部分仅替换FullMesh不同。'),
                  ('固定项','Jetty=16+8；其余WRITE、pack、batch、BS、行宽与第一部分一致。'),
                  ('数量','6 BS × 3行宽 × 3种规模/分组 × 2通路 = 108项。'),
                  ('单元格顺序','独立32P / 64P flat64 / 64P group32；同行固定同一通路。'),
                  ('payload比较','独立32P与64P的每卡payload可能不同；flat64与group32均为64P，分组改变发送阶段顺序，仍保留跨组路由。CSV列出每卡实际payload。')])
    for bs in (32,64,128,256,512,1024):
        lines += [f'### BS={bs}',''];body=[]
        for width in (5120,5280,10240):
            for path in ('all_urma','all_mem'):
                values=[find('groups32',bs,width,path,mode='standalone32'),find('groups64',bs,width,path),find('groups64',bs,width,path,mode='group32')]
                body.append([width,'全URMA' if path=='all_urma' else '全MEM',cells(values,'p50_us',True),cells(values,'total_gb_s_per_card')])
        lines+=table(['行宽（字节）','通路','通信耗时P50（μs）[32P/64P/双32分组]','每rank总有效带宽（GB/s/rank）[32P/64P/双32分组]'],body)
    lines+=['**同条件比较**：','',
            '- 全URMA，64P group32 / flat64：'+pair_note('dual32_vs_flat64_all_urma'),
            '- 全MEM，64P group32 / flat64：'+pair_note('dual32_vs_flat64_all_mem'),
            '- 64P group32与独立32P的world不同，只比较每卡有效带宽，不将比值称为同工作量耗时加速。','']
    lines+=['## 3. 按比例分流的带宽','',
            '目的：在相同64P路由下扫描URMA/MEM分流比例；另测按字节前缀与余尾切分的方案。','']
    lines+=specs([('规模与固定项','8机64卡、flat64、clos_fullmesh、Jetty=16+8；其余参数同第一部分。'),
                  ('整token分流','按确定性route ordinal选择MEM；目标比例0/20/40/60/80/100%，作用于CLOS与FullMesh。0%=全URMA，100%=全MEM。'),
                  ('实际比例','目标比例按token数选取；实际字节比例由两平面的payload账本重算，保留在bandwidth_by_condition.csv。'),
                  ('比例扫描数量','6 BS × 3行宽 × 6比例 = 108项。'),
                  ('按字节切分','整行的4KiB或8KiB整数倍前缀走URMA，余尾走MEM；不是按比例随机分配字节。'),
                  ('切分布局','5120=4096+1024，5280=4096+1184，10240=2×4096+2048或8192+2048。本矩阵未定义5120/5280的8KiB切分用例。'),
                  ('切分扫描数量','6 BS × 4种行宽/切分组合 = 24项；全URMA/MEM基线引用108项比例扫描，不重复计数。')])
    lines+=['### 3.1 整token比例扫描','',
            '单元格顺序为目标MEM比例 **0 / 20 / 40 / 60 / 80 / 100%**；“本轮最优比例”按同行每rank总有效带宽选择。','']
    wins=Counter()
    for bs in (32,64,128,256,512,1024):
        lines += [f'#### BS={bs}',''];body=[]
        for width in (5120,5280,10240):
            values=[find('ratio',bs,width,path) for path in ('all_urma','all_mixed20','all_mixed40','all_mixed60','all_mixed80','all_mem')]
            best=max(range(6),key=lambda i:values[i]['total_gb_s_per_card']);pct=(0,20,40,60,80,100)[best];wins[pct]+=1
            body.append([width,cells(values,'p50_us',True),cells(values,'total_gb_s_per_card'),str(pct)+'%'])
        lines+=table(['行宽（字节）','通信耗时P50（μs）[0/20/40/60/80/100%]','每rank总有效带宽（GB/s/rank）[0/20/40/60/80/100%]','本轮最优MEM比例'],body)
    lines+=['**本轮观察**：18个固定BS/行宽坐标中，'+ '，'.join(f'MEM {pct}%在{count}组最高' for pct,count in sorted(wins.items()))+'。最高配置只代表本轮观察，不代表稳定最优比例。','',
            '### 3.2 URMA前缀＋MEM余尾','',
            '单元格顺序为 **全URMA / 全MEM / 4KiB切分 / 8KiB切分**；整行基线均来自第三部分相同BS、行宽的比例扫描。','']
    for bs in (32,64,128,256,512,1024):
        lines += [f'#### BS={bs}',''];body=[]
        for width in (5120,5280,10240):
            values=[find('ratio',bs,width,'all_urma'),find('ratio',bs,width,'all_mem'),find('tails',bs,width,'all_tail4k'),find('tails',bs,width,'all_tail8k')]
            body.append([width,cells(values,'p50_us',True),cells(values,'total_gb_s_per_card')])
        lines+=table(['行宽（字节）','通信耗时P50（μs）[URMA/MEM/4KiB/8KiB]','每rank总有效带宽（GB/s/rank）[URMA/MEM/4KiB/8KiB]'],body)
    lines+=['## 结果文件与验证范围','',
            '- [逐条件带宽CSV](bandwidth_by_condition.csv)：312项配置、CLOS/FullMesh/总带宽、P50、实际MEM比例、每卡payload和测量来源。',
            '- [逐对比较CSV](bandwidth_pairs.csv)：匹配条件的带宽比，保留双方world、payload、耗时，避免跨工作量误比。',
            '- [完整明细Markdown](POD94_BANDWIDTH_DETAILS.md)、`cases.json`与`SOURCE_MANIFEST.json`保留完整结果和来源；八节点原始日志在上一级`raw/node0～node7`，归档和SHA256在`archives`。',
            f'- 本轮6批实际占用合计{total_window:.2f}秒，单批{min(b["npu_window_seconds"] for b in metadata["batches"]):.2f}～{max(b["npu_window_seconds"] for b in metadata["batches"]):.2f}秒；释放后再收集，批间让出至少60秒，结束后清理已确认。',
            '- 使用任务目录中的SDK兼容副本，两处未调用符号作可选加载处理；系统库和正式通信API未改。URMA的CQE错误状态检查及完成顺序语义仍为本次原实现，payload通过不能替代对这些语义的专项验证。',
            '- 全量PASS证明本轮覆盖场景的payload校验通过，不证明达到物理带宽上限或所有形状下都正确；5轮样本与跨窗口测量不构成统计显著性结论。','']
    path=Path(destination);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text('\n'.join(lines),encoding='utf-8')
    return dict(file=str(path.resolve()),detail_rows=312,sections=3,sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                ratio_best_observed=dict(wins),npu_test_run=False)
