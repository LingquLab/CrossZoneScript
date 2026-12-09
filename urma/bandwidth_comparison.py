"""按扫描条件对比有效带宽，生成离线HTML、Markdown和CSV；不调用NPU。"""
import argparse
from collections import Counter
import csv
import hashlib
import html
import io
import json
import math
from pathlib import Path
import re
import statistics


PHASES={'base':72,'groups32':36,'groups64':72,'ratio':108,'tails':24,'burst':8}


def csv_text(rows,fields):
    stream=io.StringIO(newline='');writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows);return stream.getvalue()


def target_pct(path):return 0 if path=='all_urma' else 100 if path=='all_mem' else int(path.removeprefix('all_mixed'))


def normalise(records):
    expected=PHASES if len(records)==320 else {k:v for k,v in PHASES.items() if k!='burst'}
    assert len(records)==sum(expected.values()) and len({r['name'] for r in records})==len(records)
    assert Counter(r['phase'] for r in records)==Counter(expected)
    rows=[]
    for record in records:
        assert re.fullmatch('[A-Za-z0-9_.-]+',record['name'])
        c=record['config'];m=(record.get('metrics') or {}) if record['status']=='PASS' else {};bw=m.get('bandwidth_gb_s_per_rank',{});payload=m.get('payload_bytes',{});stage=m.get('stage_summary',{})
        assert c.get('group_mode') in ('flat64','group32','standalone32','flat64p','group32p_nodrain')
        assert c['mesh_transport'] in ('urma','mem','all_urma','all_mem','all_mixed20','all_mixed40','all_mixed60','all_mixed80','all_tail4k','all_tail8k')
        assert record['qps'] in ('8:8','16:8','16:16') and c['bs'] in (32,64,128,256,512,1024) and c['row_bytes'] in (5120,5280,10240)
        world=record['nodes']*8;total=payload.get('total');mem=sum(m.get(k,{}).get('mem',0) for k in ('clos_transport_bytes','mesh_transport_bytes'))
        row=dict(case=record['name'],phase=record['phase'],status=record['status'],bs=c['bs'],row_bytes=c['row_bytes'],world=world,qps=record['qps'],
                 group_mode=c.get('group_mode'),transport=c['mesh_transport'],pack=c.get('pack'),p50_us=m.get('p50_us'),payload_bytes=total,
                 payload_bytes_per_rank=total/world if total else None,actual_mte_pct=100*mem/total if total else None,
                 measured_deployment_id=record.get('measured_deployment_id'),measured_run_id=record.get('measured_run_id'),
                 burst_effective_gb_s_per_card=stage.get('eff_total_bw_gbs'),burst_active_gb_s_per_card=stage.get('active_total_bw_gbs'),burst_tail_us=stage.get('tail_us'))
        for plane in ('clos','fullmesh','total'):row[plane+'_gb_s_per_card']=bw.get(plane,{}).get('p50')
        if record['status']=='PASS':
            assert all(isinstance(v,(int,float)) and math.isfinite(v) and v>0 for v in (row['p50_us'],row['total_gb_s_per_card'],total)),'INVALID_ACCEPTED_MEASUREMENT'
            assert all(v is None or isinstance(v,(int,float)) and math.isfinite(v) and v>=0 for v in (row['clos_gb_s_per_card'],row['fullmesh_gb_s_per_card']))
            assert sum(m.get(k,{}).get(path,0) for k in ('clos_transport_bytes','mesh_transport_bytes') for path in ('urma','mem'))==total,'BYTE_LEDGER_MISMATCH'
        else:
            for key in ('p50_us','clos_gb_s_per_card','fullmesh_gb_s_per_card','total_gb_s_per_card'):row[key]=None
        rows.append(row)
    return rows


def build_tables(rows):
    look={};tables=[];comparisons=[]
    def put(category,key,variant,row):
        group=look.setdefault((category,key),{});assert variant not in group,'DUPLICATE_SCAN_COORDINATE';group[variant]=row
    for row in rows:
        phase=row['phase'];key=(row['bs'],row['row_bytes'])
        if phase=='base':put('base',key,'QP'+row['qps']+' / mesh_'+row['transport'],row)
        if phase in ('groups32','groups64'):put('topology',key,row['group_mode']+' / '+row['transport'],row)
        if phase=='ratio':
            put('ratio',key,str(target_pct(row['transport']))+'%',row)
            if row['transport'] in ('all_urma','all_mem'):put('tails',key,'URMA基线' if row['transport']=='all_urma' else 'MTE基线',row)
        if phase=='tails':put('tails',key,'4KiB切分' if row['transport']=='all_tail4k' else '8KiB切分',row)
        if phase=='burst':put('burst',(row['pack'],),row['group_mode'],row)
    specifications=[
        ('base','64P基础：QP与FullMesh通路',['QP8:8 / mesh_urma','QP8:8 / mesh_mem','QP16:8 / mesh_urma','QP16:8 / mesh_mem']),
        ('topology','独立32P与64P分组',['standalone32 / all_urma','standalone32 / all_mem','flat64 / all_urma','flat64 / all_mem','group32 / all_urma','group32 / all_mem']),
        ('ratio','64P混合比例扫描',['0%','20%','40%','60%','80%','100%']),
        ('tails','64P尾部切分与整行通路',['URMA基线','MTE基线','4KiB切分','8KiB切分']),
        ('burst','burst-ready：pack与分组',['flat64p','group32p_nodrain'])]
    def pair(category,key,variants,a,b,label):
        left,right=variants.get(a),variants.get(b)
        if not left or not right or left['status']!='PASS' or right['status']!='PASS':return
        comparisons.append(dict(comparison=label,bs=left['bs'],row_bytes=left['row_bytes'],baseline=left['case'],candidate=right['case'],
                                baseline_gb_s_per_card=left['total_gb_s_per_card'],candidate_gb_s_per_card=right['total_gb_s_per_card'],
                                bandwidth_ratio=right['total_gb_s_per_card']/left['total_gb_s_per_card'],
                                baseline_payload_bytes_per_rank=left['payload_bytes_per_rank'],candidate_payload_bytes_per_rank=right['payload_bytes_per_rank'],
                                baseline_world=left['world'],candidate_world=right['world'],baseline_p50_us=left['p50_us'],candidate_p50_us=right['p50_us']))
    for category,title,variants in specifications:
        entries=[];winners=Counter()
        for (table_category,key),group in sorted(look.items()):
            if table_category!=category:continue
            available=[(v,group[v]) for v in variants if v in group and group[v]['status']=='PASS']
            best=max(available,key=lambda p:p[1]['total_gb_s_per_card']) if available else None
            if best:winners[best[0]]+=1
            entries.append(dict(coordinate=key,values={v:group.get(v) for v in variants},best=best[0] if best else None))
            if category=='base':
                for qp in ('8:8','16:8'):pair(category,key,group,'QP'+qp+' / mesh_urma','QP'+qp+' / mesh_mem','FullMesh_MTE_vs_URMA_QP'+qp)
                for transport in ('urma','mem'):pair(category,key,group,'QP8:8 / mesh_'+transport,'QP16:8 / mesh_'+transport,'QP16_vs_QP8_mesh_'+transport)
            if category=='topology':
                for path in ('all_urma','all_mem'):
                    pair(category,key,group,'flat64 / '+path,'group32 / '+path,'dual32_vs_flat64_'+path)
                    pair(category,key,group,'standalone32 / '+path,'group32 / '+path,'dual32_vs_standalone32_'+path)
            if category=='ratio':
                for pct in ('20%','40%','60%','80%','100%'):pair(category,key,group,'0%',pct,'mixed_'+pct+'_vs_URMA')
            if category=='tails':
                for split in ('4KiB切分','8KiB切分'):
                    for baseline in ('URMA基线','MTE基线'):pair(category,key,group,baseline,split,split+'_vs_'+baseline)
        tables.append(dict(category=category,title=title,variants=variants,entries=entries,winners=dict(winners)))
    return tables,comparisons


def render_table(table):
    fields=['每包token数'] if table['category']=='burst' else ['批大小（token/rank）','行宽（字节）']
    fields+=table['variants']+['本轮最高带宽配置']
    values=[]
    for entry in table['entries']:
        cells=list(entry['coordinate'])
        for variant in table['variants']:
            row=entry['values'][variant]
            cells.append('—' if row is None else {'PENDING':'待跑','FAIL':'失败','BLOCKED':'中断'}.get(row['status'],row['status']) if row['status']!='PASS' else f'{row["total_gb_s_per_card"]:.3f}')
        cells.append(entry['best'] or '无完整结果');values.append(cells)
    markdown=['| '+' | '.join(fields)+' |','| '+' | '.join(['---']*len(fields))+' |']
    markdown+=['| '+' | '.join(map(str,row))+' |' for row in values]
    markup='<div class="table"><table><thead><tr>'+''.join('<th>'+html.escape(v)+'</th>' for v in fields)+'</tr></thead><tbody>'
    markup+=''.join('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in row)+'</tr>' for row in values)+'</tbody></table></div>'
    return '\n'.join(markdown),markup,fields,values


def write_markdown_document(cases_file,destination,implementation=None):
    """按基础Dispatch、分组发送、比例分流三场景生成单份Markdown。"""
    records=json.loads(Path(cases_file).read_text(encoding='utf-8'));rows=normalise(records);tables,pairs=build_tables(rows)
    dispatch=[r for r in rows if r['phase']!='burst'];burst=[r for r in rows if r['phase']=='burst']
    passed=lambda values:sum(r['status']=='PASS' for r in values)
    by_category={t['category']:t for t in tables}
    def pair_summary(prefixes):
        grouped={}
        for pair in pairs:
            if pair['comparison'].startswith(prefixes):grouped.setdefault(pair['comparison'],[]).append(pair['bandwidth_ratio'])
        result=['| 对比 | 配对数 | 带宽比最小/中位/最大 | 候选更高的配对数 |','| --- | ---: | --- | ---: |']
        for label,ratios in grouped.items():result.append(f'| {label} | {len(ratios)} | {min(ratios):.4f}/{statistics.median(ratios):.4f}/{max(ratios):.4f} | {sum(v>1 for v in ratios)} |')
        return result
    lines=['# POD94 带宽扫描对比报告','',
           '主报告按测试计划分为三个场景：基础Dispatch带宽扫描、分组发送带宽、按比例分流带宽。三类场景共'+str(passed(dispatch))+'/312项通过。'+('burst-ready补充数据为'+str(passed(burst))+'/8项通过，单列附录。尚未完成项保留待跑标记。' if burst else '本轮仅测Dispatch，burst-ready不在本轮范围内。'),' ',
           '带宽统一为GB/s/卡（有效载荷口径），不是物理链路带宽。主表列总有效带宽，附录逐项列CLOS、FullMesh及总带宽。带宽比=候选带宽÷基线带宽，大于1表示候选本轮带宽更高。','',
           ('**本轮使用MEM32实现**：32个AIV memory worker按行分配任务，每个worker使用8槽UB循环缓冲；复用槽时等待MTE3，阶段结束排空。全部312项重新测量，没有混入旧版8-worker结果。' if implementation=='mem32-ring8' else '**MTE结果需按当前实现解释**：MTE路径逐行同步拷贝，allTraffic只配置8个memory worker，不能把本轮低带宽直接解释为MEM硬件带宽上限。样本重算及实现检查见比例分流部分的补充核验。'),' ',
           '## 1. 基础Dispatch带宽扫描','',
           '本场景72项。固定64P、flat64、WRITE、split core，不使用Data-as-Flag；每项5轮热身＋5轮测量。BS为32/64/128/256/512/1024，行宽为5120/5280/10240 bytes。QP表示6口/2口jetty配置。','',
           '### 1.1 各条件下的带宽','',
           'CLOS保持URMA，比较FullMesh的URMA/MTE通路及QP8:8、16:8。每行固定BS和行宽。','',render_table(by_category['base'])[0],
           '','### 1.2 匹配条件的通路与QP对比','',
           '只配对相同BS、行宽及其余参数的结果。FullMesh_MTE_vs_URMA表示替换FullMesh通路；QP16_vs_QP8表示6口jetty配置由8改为16，2口保持8。','']
    lines+=pair_summary(('FullMesh_','QP16_'))
    lines+=['','## 2. 分组发送的带宽','',
            '本场景108项：独立32P的36项，加上64P flat64与双32分组的72项。固定QP16:8，同时测试all_urma及all_mem，后者同时覆盖CLOS和FullMesh。','',
            '### 2.1 不同world与分组下的带宽','',render_table(by_category['topology'])[0],
            '','### 2.2 匹配BS、行宽和通路的分组对比','',
            'dual32_vs_flat64表示64P内双32分组相对flat64；dual32_vs_standalone32表示64P双32分组相对独立32P。world与通信对象可能改变每卡payload，带宽比不等于同工作量耗时加速比。附录保留每卡payload。','']
    lines+=pair_summary(('dual32_',))
    lines+=['','## 3. 按比例分流的带宽','',
            '本场景包含整token比例分流108项，以及URMA前缀/MTE余尾切分24项。分流粒度分别展示；基线重复引用，不重复计作新用例。','',
            '### 3.1 整token比例分流','',
            '固定64P flat64、QP16:8，目标MTE token比例为0/20/40/60/80/100%。0%为全URMA，100%为全MTE，作用于两个通信平面。目标比例按token数量配置，实际payload比例见附录。','',render_table(by_category['ratio'])[0],
            '','### 3.2 比例分流相对全URMA的带宽变化','']
    lines+=pair_summary(('mixed_',))
    lines+=['','### 3.3 按行切分的分流补充实验','',
            '固定64P flat64、QP16:8。整行URMA/MTE基线来自相同BS和行宽的比例扫描，不能与只改变FullMesh的基础表混用。切分使用URMA前缀与MTE余尾：5120=4096+1024，5280=4096+1184，10240=2×4096+2048或8192+2048。','',render_table(by_category['tails'])[0],
            '','### 3.4 切分相对整行基线的带宽变化','']
    lines+=pair_summary(('4KiB','8KiB'))
    lines+=['','### 结果解释范围','',
            '- 最高值仅为当前已测条件中的本轮观察值。样本较少且跨多个空闲窗口，不证明统计显著性或稳定优势。',
            '- 不用不同BS、行宽或拓扑的阶段中位数替代逐条件带宽；对比时保持其余条件一致。',
            '- 使用本任务目录内SDK兼容副本，两处未调用符号作可选加载修补。不等同于未修补SDK基线通过，系统库与正式通信API未改。',
            '- 原始日志含未采纳的中断批次，正式状态以cases.json为准。报告只读取已导出的数据，不运行NPU。','',
            '## 附录A：全部已通过用例的拆分带宽','',
            '| 阶段 | 批大小（token/rank） | 行宽（字节） | rank数量 | 队列配置 | 分组 | 通路 | 每包token数 | 实际MEM比例（%） | 跨节点带宽（GB/s/rank） | 同节点带宽（GB/s/rank） | 总带宽（GB/s/rank） | 通信耗时P50（μs） | 有效载荷（字节/rank） |',
            '| --- | ---: | ---: | ---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |']
    number=lambda value:'—' if value is None else f'{value:.3f}'
    for row in rows:
        if row['status']!='PASS':continue
        values=[row['phase'],row['bs'],row['row_bytes'],row['world'],row['qps'],row['group_mode'],row['transport'],row['pack'],number(row['actual_mte_pct']),
                *[number(row[p+'_gb_s_per_card']) for p in ('clos','fullmesh','total')],number(row['p50_us']),number(row['payload_bytes_per_rank'])]
        lines.append('| '+' | '.join(map(str,values))+' |')
    if burst:lines+=['','## 附录B：burst-ready补充数据及待完成项','',
            '独立分支、64P、BS256、BF16 hidden5120（行宽10240 bytes）、QP16:16，10轮热身＋10轮测量；ready时序0/10/20µs，对应256/256/1024 tokens。pack和分组数据单列，不混入上述三场景结论。','',
            render_table(by_category['burst'])[0],'','未测完项不按0带宽处理：','']
    for row in rows:
        if row['status']!='PASS':lines.append('- `'+row['case']+'`：'+row['status']+'。')
    lines+=['','## 附录'+('C' if burst else 'B')+'：测量来源','', '| 测量部署ID | 已通过项数 |','| --- | ---: |']
    for identifier,count in Counter(r.get('measured_deployment_id') for r in rows if r['status']=='PASS').items():lines.append(f'| `{identifier}` | {count} |')
    lines+=['','逐项测量运行ID、原始日志位置及样本保存在同目录cases.json；八节点原始文件在上一级raw/node0～node7。旧控制部署结果保留原测量来源，不当作新控制版本实测。','']
    path=Path(destination);path.parent.mkdir(parents=True,exist_ok=True);path.write_text('\n'.join(lines),encoding='utf-8')
    return dict(file=str(path.resolve()),dispatch_passed=passed(dispatch),burst_passed=passed(burst),pending=sum(r['status'] not in ('PASS','FAIL') for r in rows),
                detail_rows=sum(r['status']=='PASS' for r in rows),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),npu_test_run=False)


def write_comparison(cases_file,destination):
    cases_file=Path(cases_file);destination=Path(destination);destination.mkdir(parents=True,exist_ok=True)
    records=json.loads(cases_file.read_text(encoding='utf-8'));rows=normalise(records);tables,pairs=build_tables(rows)
    passed=sum(r['status']=='PASS' for r in rows);pending=sum(r['status'] not in ('PASS','FAIL') for r in rows)
    intro=f'本报告回答各扫描条件下的有效带宽。已采纳{passed}/320项，待完成{pending}项；所有表格均为每卡总有效带宽GB/s。空白表示该条件未定义，待跑表示尚无完整测量，不按0处理。'
    notes=[
        '基础64P表的mesh_mem仅把FullMesh改为MTE，CLOS保持URMA；QP表示6口/2口jetty配置。拓扑与比例表的all_mem覆盖CLOS和FullMesh。',
        '表格按相同BS和row_bytes展开。不同分组或world可能改变通信对象及每卡payload，带宽比不等于同工作量耗时加速；逐对CSV保存双方payload、world和P50。',
        '比例表的列为目标MTE token比例，实际payload比例见bandwidth_by_condition.csv。尾部4KiB/8KiB表示URMA分段粒度：5120=4096+1024，5280=4096+1184，10240=2×4096+2048或8192+2048；余尾使用MTE。',
        '尾部表的URMA/MTE整行基线取自同BS、行宽、QP16:8、flat64的比例扫描；不与只改变FullMesh的基础表混用。',
        'Dispatch为5轮热身＋5轮测量；burst为独立分支10＋10轮，BS256、BF16 hidden5120、行宽10240、QP16:16、ready 0/10/20µs。已测pack和分组未覆盖全部8项。',
        'CLOS、FullMesh及total均采用原始字节账本定义的每卡有效载荷带宽；不是物理端口带宽。HTML图表可切换这三个指标，CSV保存拆分值。不同配置不可用阶段总中位数代替逐条件比较。',
        '本轮最高带宽只是在当前已测配置中的观察值。样本较少且跨多个空闲窗口，不证明稳定优势。沿用旧控制部署的结果保留原measured_deployment_id和measured_run_id，不能冒充新控制版本实测。',
        'SDK仅在任务目录副本中对两处未调用符号作可选加载兼容修补，不代表未修补SDK基线通过。中断批次的原始日志另行保留，不把其中的局部PASS当成正式结果。']
    md=['# POD94 带宽条件对比报告','',intro,'','## 比较口径','']+['- '+line for line in notes]+['','## 本轮匹配条件的带宽变化','',
        '| 对比 | 配对数 | 候选/基线带宽比最小/中位/最大 | 候选带宽更高的配对数 |','| --- | ---: | --- | ---: |']
    paired={}
    for pair in pairs:paired.setdefault(pair['comparison'],[]).append(pair['bandwidth_ratio'])
    summaries={}
    for label,ratios in paired.items():
        summary=dict(pairs=len(ratios),min=min(ratios),median=statistics.median(ratios),max=max(ratios),higher=sum(v>1 for v in ratios));summaries[label]=summary
        md.append(f'| {label} | {len(ratios)} | {min(ratios):.4f}/{statistics.median(ratios):.4f}/{max(ratios):.4f} | {summary["higher"]} |')
    body=['<h1>POD94 带宽条件对比报告</h1><p>'+html.escape(intro)+'</p><nav><a href="bandwidth_by_condition.csv">全部条件的拆分带宽CSV</a> · <a href="bandwidth_pairs.csv">逐对比较CSV</a> · <a href="best_observed_by_condition.csv">各条件最高已测带宽</a></nav><h2>比较口径</h2><ul>'+''.join('<li>'+html.escape(v)+'</li>' for v in notes)+'</ul>']
    body.append('<p>筛选图表中的阶段与行宽，可比较带宽随BS或pack的变化；悬停数据点查看配置。下方完整表格保留所有条件。</p>'+CHART)
    winners=[]
    for table in tables:
        text,markup,fields,values=render_table(table)
        observations='；'.join(f'{name}在{count}组条件下为本轮最高' for name,count in table['winners'].items())
        md+=['','## '+table['title'],'',observations+'。','',text]
        body+=['<h2>'+html.escape(table['title'])+'</h2><p>'+html.escape(observations)+'</p>',markup]
        csv_rows=[dict(zip(fields,row)) for row in values]
        (destination/('table_'+table['category']+'.csv')).write_text(csv_text(csv_rows,fields),encoding='utf-8-sig')
        for entry in table['entries']:
            if not entry['best']:continue
            row=entry['values'][entry['best']]
            winners.append(dict(category=table['category'],bs=row['bs'],row_bytes=row['row_bytes'],pack=row['pack'] if table['category']=='burst' else '',
                                winning_variant=entry['best'],bandwidth_gb_s_per_card=row['total_gb_s_per_card'],case=row['case']))
    md+=['','## 逐例与原始数据','',
         '- bandwidth_by_condition.csv：全部320项的CLOS、FullMesh、总带宽、P50、payload及测量来源。',
         '- bandwidth_pairs.csv：逐对带宽变化和双方负载条件；best_observed_by_condition.csv：各表每组条件的最高已测带宽。',
         '- cases.json与raw目录：保存的逐例结果及八节点原始日志。raw包含未被正式采纳的中断批次，正式通过与否以cases.json为准。',
         '- BANDWIDTH_COMPARISON.html：离线筛选图表和完整对比表，无网络或额外Python包依赖。','']
    columns=list(rows[0]);(destination/'bandwidth_by_condition.csv').write_text(csv_text(rows,columns),encoding='utf-8-sig')
    (destination/'bandwidth_pairs.csv').write_text(csv_text(pairs,list(pairs[0])),encoding='utf-8-sig')
    (destination/'best_observed_by_condition.csv').write_text(csv_text(winners,list(winners[0])),encoding='utf-8-sig')
    (destination/'BANDWIDTH_COMPARISON.md').write_text('\n'.join(md),encoding='utf-8')
    chart_data=[]
    for table in tables:
        for entry in table['entries']:
            for variant,row in entry['values'].items():
                if row:chart_data.append(dict(category=table['category'],variant=variant,**row))
    data=json.dumps(chart_data,ensure_ascii=False).replace('<','\\u003c')
    page='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>POD94 带宽条件对比</title>'+STYLE+'<body><main>'+''.join(body)+'</main><script>const DATA='+data+';'+SCRIPT+'</script></body></html>'
    (destination/'BANDWIDTH_COMPARISON.html').write_text(page,encoding='utf-8')
    result=dict(cases_passed=passed,cases_pending=pending,tables={t['category']:len(t['entries']) for t in tables},paired_bandwidth=summaries,
                cases_sha256=hashlib.sha256(cases_file.read_bytes()).hexdigest(),report=str(destination/'BANDWIDTH_COMPARISON.html'))
    (destination/'bandwidth_summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result


STYLE='''<style>body{font:15px system-ui,sans-serif;background:#f5f7fb;color:#17263c;margin:0}main{max-width:1400px;margin:auto;padding:28px}h1{font-size:30px}h2{margin-top:36px}p,li{line-height:1.65}.table{overflow:auto;background:white;border:1px solid #dce2ec;border-radius:10px}table{border-collapse:collapse;white-space:nowrap;font-variant-numeric:tabular-nums;width:100%}th,td{padding:9px 13px;border-bottom:1px solid #e7ebf2;text-align:right}th{background:#eaf0f8}td:last-child,th:last-child{text-align:left}.chart{background:white;border:1px solid #dce2ec;border-radius:12px;padding:18px}select{font:inherit;padding:6px;margin:5px 18px 10px 4px}svg{width:100%;min-width:650px}#plot{overflow:auto}#legend{display:flex;flex-wrap:wrap;gap:14px;font-size:13px}.swatch{display:inline-block;width:16px;height:4px;vertical-align:middle;margin-right:5px}</style>'''
CHART='''<div class="chart"><label>扫描维度<select id="category"><option value="base">基础QP/FullMesh</option><option value="topology">32P/64P与分组</option><option value="ratio">MTE比例</option><option value="tails">尾部切分</option><option value="burst">burst pack</option></select></label><label>行宽<select id="rowbytes"><option>5120</option><option>5280</option><option>10240</option></select> bytes</label><label>带宽指标<select id="metric"><option value="total_gb_s_per_card">总有效带宽</option><option value="clos_gb_s_per_card">CLOS</option><option value="fullmesh_gb_s_per_card">FullMesh</option></select></label><div id="plot"></div><div id="legend"></div><p>纵轴：所选指标的每卡有效带宽 GB/s。横轴为离散BS或pack；未完成项不画成0。</p></div>'''
SCRIPT=r'''
const palette=['#1762c4','#e86b17','#159464','#8b4ab9','#c53659','#87751a'];
const category=document.getElementById('category'),rowbytes=document.getElementById('rowbytes'),metric=document.getElementById('metric');
function draw(){
 const mode=category.value,rb=Number(rowbytes.value),measure=metric.value;rowbytes.disabled=mode==='burst';
 const raw=DATA.filter(r=>r.category===mode&&(mode==='burst'||r.row_bytes===rb));
 const variants=[...new Set(raw.map(r=>r.variant))],xs=mode==='burst'?[1,2,3,4]:[32,64,128,256,512,1024];
 const good=raw.filter(r=>r.status==='PASS'&&Number.isFinite(r[measure])),max=Math.max(1,...good.map(r=>r[measure]))*1.12;
 const W=1100,H=420,L=88,R=35,T=25,B=65,x=v=>L+xs.indexOf(v)*(W-L-R)/(xs.length-1),y=v=>H-B-v/max*(H-T-B);
 let s=`<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="条件带宽曲线">`;
 for(let n=0;n<=5;n++){const v=max*n/5;s+=`<line x1="${L}" x2="${W-R}" y1="${y(v)}" y2="${y(v)}" stroke="#e4e9f1"/><text x="${L-10}" y="${y(v)+5}" text-anchor="end" font-size="12">${v.toFixed(1)}</text>`;}
 xs.forEach(v=>s+=`<text x="${x(v)}" y="${H-B+26}" text-anchor="middle" font-size="13">${v}</text>`);
 s+=`<text x="${W/2}" y="${H-8}" text-anchor="middle">${mode==='burst'?'pack':'BS'}</text><text x="18" y="20" font-size="13">GB/s/卡</text>`;
 variants.forEach((variant,i)=>{const color=palette[i%palette.length];let segment=[];
  function flush(){if(segment.length>1)s+=`<polyline points="${segment.join(' ')}" fill="none" stroke="${color}" stroke-width="2.5"/>`;segment=[];}
  xs.forEach(v=>{const r=raw.find(z=>z.variant===variant&&(mode==='burst'?z.pack:z.bs)===v);if(!r||r.status!=='PASS'||!Number.isFinite(r[measure])){flush();return;}segment.push(`${x(v)},${y(r[measure])}`);});flush();
  good.filter(r=>r.variant===variant).forEach(r=>{const v=mode==='burst'?r.pack:r.bs;const title=`${variant}; BS=${r.bs}; row=${r.row_bytes}; BW=${r[measure].toFixed(3)} GB/s/卡; P50=${r.p50_us.toFixed(3)} µs; payload/rank=${r.payload_bytes_per_rank}`;s+=`<circle cx="${x(v)}" cy="${y(r[measure])}" r="4.5" fill="${color}"><title>${title}</title></circle>`;});
 });s+='</svg>';document.getElementById('plot').innerHTML=s;
 const legend=document.getElementById('legend');legend.textContent='';variants.forEach((v,i)=>{let span=document.createElement('span'),mark=document.createElement('i');mark.className='swatch';mark.style.background=palette[i%palette.length];span.append(mark,document.createTextNode(v));legend.append(span);});
}category.addEventListener('change',draw);rowbytes.addEventListener('change',draw);metric.addEventListener('change',draw);draw();
'''


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--cases',type=Path,default=Path(__file__).with_name('cases.json'));parser.add_argument('--output',type=Path,default=Path(__file__).parent)
    args=parser.parse_args();print(json.dumps(write_comparison(args.cases,args.output),ensure_ascii=False))
