"""从已导出的rank0日志重算MTE对照用例的延迟和带宽，不运行NPU。"""
from collections import Counter
import json
import math
from pathlib import Path,PurePosixPath
import os
import statistics

from bandwidth_comparison import normalise
from pod_export_bandwidth_scan import windows_extended_name


def audit_memory_timing(cases_file,export_root,limit=6):
    records=json.loads(Path(cases_file).read_text(encoding='utf-8'));rows=normalise(records);by_name={r['name']:r for r in records}
    pairs={}
    for row in rows:
        if row['status']!='PASS' or row['phase'] not in ('groups32','groups64','ratio') or row['transport'] not in ('all_mem','all_urma'):continue
        key=(row['phase'],row['bs'],row['row_bytes'],row['qps'],row['group_mode'],row['world'])
        pairs.setdefault(key,{})[row['transport']]=row
    selected=[]
    for group in pairs.values():
        if 'all_mem' in group and 'all_urma' in group:
            mem,urma=group['all_mem'],group['all_urma'];selected.append((mem['total_gb_s_per_card']/urma['total_gb_s_per_card'],mem,urma))
    selected.sort(key=lambda p:p[0]);results=[];cache={}
    directory=Path(export_root).absolute()/'raw/node0'
    if os.name=='nt':directory=Path(windows_extended_name(str(directory)))
    def samples(row):
        source=by_name[row['case']];folder=PurePosixPath(source['logs']['0']).relative_to('/opt/tilexr-comm-nightly-86d5')
        local=directory/Path(*folder.parts)
        if local not in cache:
            paths=list(local.rglob('rank0.log'));assert len(paths)==1,'RANK0_LOG_AMBIGUOUS'
            blocks={};current=None
            for line in paths[0].read_text(encoding='utf-8',errors='replace').splitlines():
                if line.startswith('URMA_CASE_BEGIN '):current=line.split(' ',1)[1];blocks[current]=[]
                elif current is not None and line.startswith('URMA_SAMPLE '):blocks[current].append(json.loads(line.split(' ',1)[1]))
            cache[local]=blocks
        values=cache[local][row['case']]
        assert len(values)==5 and all(len(v)==row['world'] and all(math.isfinite(t) and t>0 for t in v) for v in values)
        worst=[max(v) for v in values];latency=statistics.median(worst)
        bandwidth=statistics.median(row['payload_bytes']/(1000*t*row['world']) for t in worst)
        assert math.isclose(latency,row['p50_us'],rel_tol=1e-7,abs_tol=1e-6),'RAW_LATENCY_MISMATCH'
        assert math.isclose(bandwidth,row['total_gb_s_per_card'],rel_tol=1e-7,abs_tol=1e-6),'RAW_BANDWIDTH_MISMATCH'
        return dict(samples=len(values),p50_us=latency,recomputed_gb_s_per_card=bandwidth,
                    median_rank_p50_us=statistics.median(statistics.median(v) for v in values),
                    worst_to_median_rank=statistics.median(max(v)/statistics.median(v) for v in values),
                    slowest_ranks=dict(Counter(str(v.index(max(v))) for v in values)))
    for ratio,mem,urma in selected[:limit]:
        results.append(dict(phase=mem['phase'],bs=mem['bs'],row_bytes=mem['row_bytes'],world=mem['world'],group_mode=mem['group_mode'],
                            mem_case=mem['case'],urma_case=urma['case'],mem_gb_s_per_card=mem['total_gb_s_per_card'],urma_gb_s_per_card=urma['total_gb_s_per_card'],
                            bandwidth_ratio=ratio,payload_equal=mem['payload_bytes']==urma['payload_bytes'],mem_timing=samples(mem),urma_timing=samples(urma)))
    return dict(status='SAVED_SAMPLE_AUDIT_PASS',pairs_available=len(selected),pairs_checked=len(results),cases=results,npu_test_run=False,
                limitation='This checks saved event measurements and arithmetic; it does not independently validate the event timer or isolate MTE hardware capacity.')


def audit_markdown(audit):
    lines=['### 3.5 MTE低带宽：已有样本与实现检查','',
           '以下只核验已保存的ACL事件样本与带宽计算，并检查固定提交的执行路径；没有运行新的NPU试验，不能据此独立校准事件计时或认定硬件带宽上限。','',
           '| 场景 | BS | 行宽 | 分组 | URMA GB/s/卡 | MTE GB/s/卡 | MTE/URMA | MTE P50 µs | MTE最慢rank/中位rank耗时 |','| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |']
    for row in audit['cases']:
        lines.append(f'| {row["phase"]} | {row["bs"]} | {row["row_bytes"]} | {row["group_mode"]} | {row["urma_gb_s_per_card"]:.3f} | {row["mem_gb_s_per_card"]:.3f} | {row["bandwidth_ratio"]:.4f} | {row["mem_timing"]["p50_us"]:.3f} | {row["mem_timing"]["worst_to_median_rank"]:.3f} |')
    lines+=['',
            '核验结果：上述匹配对照的5轮原始rank耗时可以重算出报告中的P50和总有效带宽；重算一致不能证明事件计时本身绝无偏差。','',
            '固定源码589a3af5ca92下可确认的实现因素：','',
            '- device/bench.cpp的MTE热路径逐行执行GM→单个UB缓冲→远端GM，每行等待MTE2_MTE3和MTE3_MTE2事件，下一行不能与上一行传输重叠。源码未在该路径做双缓冲或多行合并。',
            '- host/round.cpp按每行生成MeshTask；host/plan.cpp的allTraffic路径只创建8个memory worker，并按peer取模分配。高负载QP16:8的URMA路径可有24个CLOS队列和7个FullMesh队列，活跃队列/核数不等价。',
            '- host/main.cpp的ACL起止事件包住kernel，初始化、输入准备、Host barrier和样本AllGather在计时外；run.py使用实际字节账本除以全体最慢rank耗时及world。现有代码未见明显的初始化误计入或ms/µs换算错误。','',
            '与TileXR现有Memory Dispatch的对照（src/ep/kernels/tilexr_ep_dispatch_memory_kernel.h）：','',
            '| 项目 | 当前bench MTE | TileXR MoeDispatchMemory发送端 |','| --- | --- | --- |',
            '| 输入/发送缓冲 | 单个约11KiB scratch逐行复用 | BUFFER_NUM=2输入队列；发送槽由剩余UB容量决定，最多8个 |',
            '| 等待位置 | 每行读后等、写后等，再处理下一行 | TokenToExpert只在复用循环发送槽时等待对应MTE3_V，发出后递增槽号 |',
            '| 完成确认 | 行内等待，末尾MTE3_S | SendToMoeExpert末尾逐槽等待，保证在途发送排空 |',
            '| 并行任务划分 | 固定8个memory worker、按peer取模 | 按moeUsedAivNum_对route交错分配 |','',
            '因此当前bench没有复现库内MEM发送调度，不能作为TileXR MEM性能基线。修正应借鉴循环多缓冲、延迟到槽位复用时等待和按AIV分摊任务，同时保持本次无Data-as-Flag、相同payload及完成校验语义；不能为了提速省略必要的同步或直接引入整套算子计数、量化、flag开销。','',
            '当前判断：数据首先反映这套逐行同步、有限worker的MTE实现，而非MTE硬件峰值；实现效率和测量口径均需标注。尚未用单路径、多行合并/流水及独立设备内计时对照隔离具体占比，因此不把全部差距归因于单一原因，也不据此宣布MEM硬件异常。','',
            '### 3.6 URMA实现审查与可比性','',
            '确认的执行方式：Host预先编表，kernel在UB构造WQE，经MTE3写入SQ，等待发布完成后用st_dev敲doorbell；普通Dispatch每8条WQE提交一批，每条请求CQE，先提交本队列全部批次，再逐CQE排空。single入口实际使用SIMD构包。','',
            '发现的缺口与限制：','',
            '- CQ错误检查缺口：device/bench.cpp的正常Drain只依据owner位回收，没有像SDK UDMAPollCQ那样校验status/substatus和完成entryIdx。owner翻转并不等于成功完成；这是代码层面可确认的防错缺口，但尚无证据表明已采纳样本实际出现过错误CQE。',
            '- 完成与排序要求尚需对齐：普通bench WQE使用COMPLETION=0x20，SDK UDMAWrite默认ORDERED_COMPLETION=0x22；另有优化路径的阶段尾0x2D。不能把这些标志无条件视为等价，也不能未经语义核验就直接替换某个数值。',
            '- 并行度不同：QP16:8时URMA可有24个CLOS及7个FullMesh活跃队列/block，全MTE固定8个memory worker。混合分流还可能同时运行两类block，因此比例变化也改变资源分配。',
            '- 性能优化程度不同：普通URMA描述符生产采用逐批MTE2→SIMD→MTE3同步，共用缓冲；并未复用优化多jetty路径的双缓冲描述符生产。NIC已提交的数据仍能与后续构包重叠，不能因此说整个URMA数据面完全串行。每条WQE的CQE回收成本也计入测量，不能称为URMA峰值。','',
            '原始Host planner的CPU核验（固定提交589a3af5ca92，rank0、64P、行宽10240、QP16:8；没有启动NPU）：','',
            '| BS | 两条路径每卡payload bytes | URMA活跃block | MTE活跃block | URMA单block最大行数 | MTE单block最大行数 |',
            '| ---: | ---: | ---: | ---: | ---: | ---: |',
            '| 32 | 1935360 | 31 | 8 | 8 | 24 |',
            '| 256 | 15482880 | 31 | 8 | 63 | 192 |',
            '| 1024 | 61931520 | 31 | 8 | 252 | 768 |','',
            '处理顺序应是先补齐CQ错误与完成语义校验，再在同等核预算、合理多缓冲实现下比较；同时保留允许各路径各自调优的另一组结果。现有315项通过表示已有payload与样本检查通过，不证明两种实现已同等优化，也不应据此推导硬件带宽优劣。','']
    return '\n'.join(lines)
