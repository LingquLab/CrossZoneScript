"""只读取保存的检查点，生成有来源记录的部分或完整测试报告；只使用标准库。"""
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import statistics


PHASE_COUNTS={'base':72,'groups32':36,'groups64':72,'ratio':108,'tails':24,'burst':8}
PHASE_LABELS={'base':'基础64P','groups32':'独立32P','groups64':'64P分组对比','ratio':'URMA/MTE比例','tails':'URMA前缀/MTE尾部','burst':'burst-ready'}


def csv_text(rows,fields):
    stream=io.StringIO(newline='');writer=csv.DictWriter(stream,fieldnames=fields)
    writer.writeheader();writer.writerows(rows);return stream.getvalue()


def distribution(values):
    return dict(min=min(values),median=statistics.median(values),max=max(values)) if values else None


def analyse(records):
    assert len(records)==320 and len({r['name'] for r in records})==320,'CASE_COUNT_OR_DUPLICATE'
    assert all(r['phase'] in PHASE_COUNTS for r in records),'UNKNOWN_PHASE'
    coverage={}
    for phase,expected in PHASE_COUNTS.items():
        rows=[r for r in records if r['phase']==phase];assert len(rows)==expected,'PHASE_COUNT: '+phase
        assert all(r['status'] in ('PASS','FAIL','PENDING','BLOCKED') for r in rows),'RUNNING_CASE_IN_REPORT'
        passed=[r for r in rows if r['status']=='PASS']
        for row in passed:
            metrics=row.get('metrics') or {}
            latency=metrics.get('p50_us');bandwidth=metrics.get('bandwidth_gb_s_per_rank',{}).get('total',{}).get('p50')
            assert all(isinstance(v,(int,float)) and math.isfinite(v) and v>0 for v in (latency,bandwidth)),'INVALID_PASS_METRIC'
            payload=metrics.get('payload_bytes',{}).get('total',0)
            accounted=sum(metrics.get(k,{}).get(path,0) for k in ('clos_transport_bytes','mesh_transport_bytes') for path in ('urma','mem'))
            assert payload>0 and accounted==payload,'PAYLOAD_LEDGER_MISMATCH'
        failed=sum(r['status']=='FAIL' for r in rows)
        coverage[phase]=dict(expected=expected,passed=len(passed),failed=failed,pending=expected-len(passed)-failed,
                             case_p50_us=distribution([r['metrics']['p50_us'] for r in passed]),
                             case_total_gb_s_per_card=distribution([r['metrics']['bandwidth_gb_s_per_rank']['total']['p50'] for r in passed]))
    comparisons=[]
    for phase,key,baseline,candidate,label in [('base','mesh_transport','urma','mem','mesh_mem_vs_urma'),('groups64','group_mode','flat64','group32','dual32_vs_flat64')]:
        groups={}
        for row in records:
            if row['phase']!=phase or row['status']!='PASS':continue
            config={k:v for k,v in row['config'].items() if k!=key}
            identity=json.dumps(config,sort_keys=True);groups.setdefault(identity,{})[row['config'][key]]=row
        for pair in groups.values():
            if baseline not in pair or candidate not in pair:continue
            a,b=pair[baseline],pair[candidate];config=a['config']
            comparisons.append(dict(comparison=label,bs=config['bs'],row_bytes=config['row_bytes'],qps=a['qps'],transport=config.get('mesh_transport'),
                                    baseline=a['name'],candidate=b['name'],baseline_p50_us=a['metrics']['p50_us'],candidate_p50_us=b['metrics']['p50_us'],
                                    baseline_payload_bytes=a['metrics']['payload_bytes']['total'],candidate_payload_bytes=b['metrics']['payload_bytes']['total'],
                                    baseline_total_gb_s_per_card=a['metrics']['bandwidth_gb_s_per_rank']['total']['p50'],candidate_total_gb_s_per_card=b['metrics']['bandwidth_gb_s_per_rank']['total']['p50'],
                                    p50_time_ratio=a['metrics']['p50_us']/b['metrics']['p50_us']))
    ratio=[]
    groups={}
    for row in records:
        if row['phase']=='ratio' and row['status']=='PASS':groups.setdefault((row['config']['bs'],row['config']['row_bytes']),[]).append(row)
    for (bs,row_bytes),rows in sorted(groups.items()):
        best=min(rows,key=lambda r:r['metrics']['p50_us']);path=best['config']['mesh_transport']
        target=0 if path=='all_urma' else 100 if path=='all_mem' else int(path.removeprefix('all_mixed'))
        ratio.append(dict(bs=bs,row_bytes=row_bytes,available_ratios=len(rows),best_observed_target_mte_pct=target,p50_us=best['metrics']['p50_us'],case=best['name']))
    return dict(coverage=coverage,passed=sum(p['passed'] for p in coverage.values()),failed=sum(p['failed'] for p in coverage.values()),
                pending=sum(p['pending'] for p in coverage.values()),comparisons=comparisons,ratio_best_observed=ratio)


def write_report(root,run_id,generator_source=None):
    root=Path(root);assert re.fullmatch('[A-Za-z0-9_.-]{1,60}',run_id)
    state=root/'state';assert not (state/'nightly-suite.active.json').exists(),'CONTROLLER_ACTIVE'
    assert not (root/'short-watch/active.lock').exists(),'WATCHER_ACTIVE'
    assert not (root/'NEEDS_SYNC.json').exists(),'INCOMPLETE_DEPLOYMENT'
    cfg=json.loads((root/'cluster.json').read_text())
    parent=state/('all-nightly-'+run_id)/'summary.json';overall=json.loads(parent.read_text())
    assert overall['run_id']==run_id and overall['deployment_id']==cfg['deployment_id'],'RUN_IDENTITY_CHANGED'
    assert overall['status'] in ('PASS','FAIL','INCOMPLETE','BLOCKED'),'RUN_NOT_TERMINAL'
    current=json.loads((root/'deployments'/cfg['deployment_id']/'manifest.json').read_text())
    inputs=[parent,root/'cluster.json',root/'deployments'/cfg['deployment_id']/'manifest.json']
    sources={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs};records=[];suites=[]
    for suite,suffix,expected in [('dispatch','-d',312),('burst','-b',8)]:
        path=state/('dispatch-nightly-'+run_id+suffix)/'summary.json';data=json.loads(path.read_text())
        sources[str(path)]=hashlib.sha256(path.read_bytes()).hexdigest()
        expected_revision=cfg['revision'] if suite=='dispatch' else cfg['burst_revision']
        assert data['revision']==expected_revision and data['deployment_id']==cfg['deployment_id'] and data['run_id']==run_id+suffix,'CHILD_IDENTITY_CHANGED'
        assert len(data['cases'])==expected
        clean=data.get('cleanup',[])
        assert len(clean)==8 and {n.get('node') for n in clean}==set(range(8)) and all(n.get('status')=='PASS' and n.get('owned_remaining')==0 for n in clean),'CLEANUP_UNCONFIRMED'
        suites.append(dict(suite=suite,revision=data['revision'],status=data['status'],run_id=data['run_id'],cleanup_confirmed=True))
        for name,case in data['cases'].items():
            item=dict(case,name=name,suite=suite,source_revision=data['revision'],checkpoint_run_id=data['run_id'])
            if item['status']=='PASS':
                assert item.get('measured_deployment_id') and item.get('measured_run_id'),'MEASUREMENT_PROVENANCE_MISSING'
                assert set(item.get('logs',{}))=={str(n) for n in range(item['nodes'])},'RANK_LOG_LOCATIONS_MISSING'
                assert all(item['logs'].values()),'RANK_LOG_LOCATIONS_MISSING'
                assert item['config'].get('warmup',5)==(10 if suite=='burst' else 5) and item['config'].get('samples',5)==(10 if suite=='burst' else 5),'MEASUREMENT_ROUNDS_CHANGED'
            records.append(item)
    analysis=analyse(records)
    assert (analysis['passed'],analysis['failed'],analysis['pending'])==(overall['cases_passed'],overall['cases_failed'],overall['cases_pending']),'AGGREGATE_COUNT_MISMATCH'
    origins={}
    for item in records:
        if item['status']!='PASS':continue
        key=item['measured_deployment_id'];origins[key]=origins.get(key,0)+1
    for identifier in origins:
        assert re.fullmatch('[0-9a-f]{64}',identifier)
        path=root/'deployments'/identifier/'manifest.json';manifest=json.loads(path.read_text())
        assert manifest['suites']==current['suites'],'MEASUREMENT_DEPLOYMENTS_DIFFER'
        sources[str(path)]=hashlib.sha256(path.read_bytes()).hexdigest()
    carried=sum(n for identifier,n in origins.items() if identifier!=cfg['deployment_id'])
    assert carried==overall.get('cases_carried',0),'CARRIED_COUNT_MISMATCH'
    comparisons={}
    for row in analysis['comparisons']:comparisons.setdefault(row['comparison'],[]).append(row['p50_time_ratio'])
    summary=dict(status='REPORT_READY',result_status='COMPLETE' if analysis['pending']==0 else 'PARTIAL',run_id=run_id,deployment_id=cfg['deployment_id'],
                 cases_passed=analysis['passed'],cases_failed=analysis['failed'],cases_pending=analysis['pending'],expected_cases=320,cases_carried=carried,
                 coverage=analysis['coverage'],measurement_origins=origins,comparison_summaries={k:dict(pairs=len(v),p50_time_ratio=distribution(v)) for k,v in comparisons.items()},
                 suites=suites,npu_test_run=False,cleanup_confirmed=True)
    generator_hash=hashlib.sha256(generator_source.encode()).hexdigest() if generator_source is not None else None
    summary['report_generator_sha256']=generator_hash
    fingerprint=hashlib.sha256(json.dumps(dict(inputs=sources,generator_sha256=generator_hash),sort_keys=True).encode()).hexdigest()
    destination=root/'reports'/(run_id+'-'+fingerprint[:12]);destination.mkdir(parents=True,exist_ok=True)
    summary['report_directory']=str(destination)
    rows=[]
    fields=['case','suite','phase','status','world','bs','row_bytes','qps','group_mode','transport','pack','pause_us','warmup','samples','p50_us','mean_us',
            'clos_gb_s_per_card','fullmesh_gb_s_per_card','total_gb_s_per_card','actual_mte_pct','burst_eff_total_bw_gbs','burst_active_total_bw_gbs','burst_tail_us',
            'measured_deployment_id','measured_run_id','reason']
    for item in records:
        c=item['config'];m=item.get('metrics') or {};bw=m.get('bandwidth_gb_s_per_rank',{});stage=m.get('stage_summary',{});payload=m.get('payload_bytes',{}).get('total',0)
        mem=sum(m.get(k,{}).get('mem',0) for k in ('clos_transport_bytes','mesh_transport_bytes'))
        row=dict(case=item['name'],suite=item['suite'],phase=item['phase'],status=item['status'],world=item['nodes']*8,bs=c.get('bs'),row_bytes=c.get('row_bytes'),qps=item['qps'],
                 group_mode=c.get('group_mode'),transport=c.get('mesh_transport'),pack=c.get('pack'),pause_us=c.get('pause_us',0),warmup=c.get('warmup',5),samples=c.get('samples',5),
                 p50_us=m.get('p50_us'),mean_us=m.get('mean_us'),actual_mte_pct=100*mem/payload if payload else None,
                 measured_deployment_id=item.get('measured_deployment_id'),measured_run_id=item.get('measured_run_id'),reason=item.get('reason'))
        for plane in ('clos','fullmesh','total'):row[plane+'_gb_s_per_card']=bw.get(plane,{}).get('p50')
        row.update(burst_eff_total_bw_gbs=stage.get('eff_total_bw_gbs'),burst_active_total_bw_gbs=stage.get('active_total_bw_gbs'),burst_tail_us=stage.get('tail_us'));rows.append(row)
    lines=['# POD94 测试结果报告','',f"已通过 **{analysis['passed']}/320** 项，失败 {analysis['failed']} 项，待完成 {analysis['pending']} 项。当前为"+('完整报告。' if not analysis['pending'] else '部分报告，不能作为320项全部通过的结论。'),'',
           f'主运行：`{run_id}`。当前部署：`{cfg["deployment_id"]}`。本报告只整理保存的数据，不运行NPU；监控和控制器已停止，八节点清理确认。','',
           f'其中 {carried} 项来自相同测量源码、SDK和二进制的旧控制部署，保留原测量部署、运行及日志路径；其余 {analysis["passed"]-carried} 项在当前部署实测。来源散列见 `SOURCE_MANIFEST.json`。','',
           '## 覆盖范围','', '| 阶段 | 计划 | 通过 | 失败 | 待完成 |','| --- | ---: | ---: | ---: | ---: |']
    for phase,p in analysis['coverage'].items():lines.append(f'| {PHASE_LABELS[phase]} | {p["expected"]} | {p["passed"]} | {p["failed"]} | {p["pending"]} |')
    lines+=['','## 测量口径','',
            '- Dispatch使用WRITE、split core、不使用Data-as-Flag，5轮热身＋5轮测量；burst使用独立分支及10＋10轮，ready时序为0/10/20µs，对应256/256/1024 tokens。两套测量分开解释。',
            '- 通信P50单位为µs；带宽为每卡有效载荷GB/s，不是链路物理带宽。阶段表统计不同配置的逐例P50范围及中位数，不是合并所有样本后计算的整体P50。',
            '- row_bytes是传输行宽。基础阶段的mem只改变FullMesh，CLOS仍用URMA；all_mem和比例阶段才覆盖两个平面。独立32P与64P负载不同，不直接作同等负载加速比。',
            '- SDK为本次任务目录内的兼容副本，已获批准将未调用的RaCtxQpBind/Unbind改为可选加载。结果不等同于未修补SDK基线通过；系统库与正式通信API未改。',
            '- 用例分布在多个空闲窗口，样本轮数较少。以下比较是本轮观察，不证明统计显著性或稳定性能优势。受外部占用或公共错误影响的整批不计入已通过结果。','',
            '## Dispatch性能概览','', '| 阶段 | 用例P50最小/中位/最大 µs | 每卡总有效带宽最小/中位/最大 GB/s |','| --- | --- | --- |']
    def fmt(d):return '无有效结果' if d is None else '/'.join(f'{d[k]:.3f}' for k in ('min','median','max'))
    for phase,p in analysis['coverage'].items():
        if phase!='burst':lines.append(f'| {PHASE_LABELS[phase]} | {fmt(p["case_p50_us"])} | {fmt(p["case_total_gb_s_per_card"])} |')
    lines+=['','## 匹配参数的耗时对比','', '配对时只排除所比较的传输通路或分组模式，匹配BS、行宽、QP及其余配置。耗时比为基线P50÷候选P50，大于1表示候选本轮耗时更低。分组可能改变通信对象和payload，因此另存双方payload及有效带宽；耗时比不等于同工作量加速比。','', '| 对比 | 配对数 | 耗时比最小/中位/最大 |','| --- | ---: | --- |']
    for label,p in summary['comparison_summaries'].items():
        title='FullMesh MTE相对URMA（CLOS保持URMA）' if label=='mesh_mem_vs_urma' else '双32分组相对flat64'
        lines.append(f'| {title} | {p["pairs"]} | {fmt(p["p50_time_ratio"])} |')
    lines+=['', '逐对数据见 `comparisons.csv`。比例扫描中各BS/行宽本轮最低P50对应的比例见 `ratio_best_observed.csv`；这只是已测配置中的最优观察值，不作为生产推荐。','',
            '## burst已完成结果','', '| 用例 | P50 µs | 每卡总有效带宽 GB/s |','| --- | ---: | ---: |']
    for row in rows:
        if row['suite']=='burst' and row['status']=='PASS':lines.append(f'| {row["case"]} | {row["p50_us"]:.3f} | {row["total_gb_s_per_card"]:.3f} |')
    lines+=['','## 尚待完成','']
    pending=[r for r in rows if r['status'] not in ('PASS','FAIL')]
    lines += [f'- `{r["case"]}`：{r["status"]}。' for r in pending] or ['无。']
    lines+=['', '恢复时仅补跑待完成项，保留现有结果和原始日志；先确认设备空闲，再使用既定批次上限和至少60秒资源让出。当前报告整理不会自动恢复用例执行。','',
            '## 文件与复核','',
            '- `results.csv`：全部320项配置、状态、指标和原测量来源；未完成项不填性能值。',
            '- `pending.csv`：尚待完成项；`comparisons.csv`和`ratio_best_observed.csv`：匹配配置比较及比例扫描。',
            '- `cases.json`：逐例配置、指标、日志位置和检查点来源；`summary.json`：机器可读汇总。',
            '- `SOURCE_MANIFEST.json`：输入检查点与部署清单散列；`FILES.json`：本报告文件散列。原始rank日志仍在各节点，不搬动、不覆盖。',
            '- `regenerate_report.py`：若随报告保存，可用系统Python重新整理后续运行：`python3 regenerate_report.py --root /opt/tilexr-comm-nightly-86d5`。默认选择机器端当前运行，也可用`--run-id`指定历史运行；只读取结果，不运行NPU。',
            '', '源码提交：'+', '.join(f'{s["suite"]} `{s["revision"]}`' for s in suites)+'。','']
    payloads={'REPORT.md':'\n'.join(lines),'summary.json':json.dumps(summary,ensure_ascii=False,indent=2),'cases.json':json.dumps(records,ensure_ascii=False,indent=2),
              'results.csv':csv_text(rows,fields),'pending.csv':csv_text(pending,fields),
              'comparisons.csv':csv_text(analysis['comparisons'],['comparison','bs','row_bytes','qps','transport','baseline','candidate','baseline_p50_us','candidate_p50_us','baseline_payload_bytes','candidate_payload_bytes','baseline_total_gb_s_per_card','candidate_total_gb_s_per_card','p50_time_ratio']),
              'ratio_best_observed.csv':csv_text(analysis['ratio_best_observed'],['bs','row_bytes','available_ratios','best_observed_target_mte_pct','p50_us','case']),
              'SOURCE_MANIFEST.json':json.dumps(dict(input_sha256=sources,input_fingerprint=fingerprint),indent=2)}
    if generator_source is not None:payloads['regenerate_report.py']=generator_source
    for path,digest in sources.items():assert hashlib.sha256(Path(path).read_bytes()).hexdigest()==digest,'INPUT_CHANGED_DURING_REPORT'
    payloads['FILES.json']=json.dumps({name:hashlib.sha256(text.encode()).hexdigest() for name,text in payloads.items()},indent=2)
    for name,text in payloads.items():
        path=destination/name
        if path.exists():assert path.read_bytes()==text.encode(),'EXISTING_REPORT_DIFFERS'
        else:
            temp=path.with_suffix(path.suffix+'.tmp');temp.write_bytes(text.encode());temp.replace(path)
    (root/'reports/LATEST.json').write_text(json.dumps(dict(run_id=run_id,report_directory=str(destination),result_status=summary['result_status']),indent=2))
    return dict(summary,report_markdown=str(destination/'REPORT.md'),files=len(payloads),input_fingerprint=fingerprint)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',type=Path,default=Path('/opt/tilexr-comm-nightly-86d5'));parser.add_argument('--run-id')
    args=parser.parse_args();run=args.run_id
    if run is None:
        config=json.loads((args.root/'cluster.json').read_text())
        run=json.loads((args.root/'state'/('dispatch-nightly-ready-'+config['revision'][:12])/'current-run.json').read_text())['run_id']
    print(json.dumps(write_report(args.root,run,Path(__file__).read_text()),ensure_ascii=False))
