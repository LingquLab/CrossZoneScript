"""Offline final audit and joint Chinese report; never launches device work."""
import hashlib
import importlib.util
import json
import math
import pathlib
import statistics
import struct

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def load(p):
    return json.loads(p.read_text())

def save(p,a):
    p.write_text(json.dumps(a,indent=2,ensure_ascii=True)+'\n')

def finalize(p,rr,failed,live):
    assert not live(p) and not live(rr) and not live(failed)
    known={
        'FINAL_ISSUE32_RESULTS.md':'553a0ff4713e34387df0c6d6969d9cfc3c97383938e47e84a864b292a8a82919',
        'FINAL_ISSUE32_RESULTS.json':'6e996f93830ad9b956c10531bb1ac0650fdf74f5962204dff0770d30acfc2239',
        'FINAL_ISSUE32_PROVENANCE.json':'34959e64cda74d8a830f2ea51ae4b7a4f585cf26f0439991a7d8d5af1c897985',
        'CLOCK_CALIBRATION.json':'3d624d74c326dd79ac3ad6e75074292cfcf4a1b2aebb8d4d408a29ab3bc5084e'}
    assert all(sha(p/n)==h for n,h in known.items())
    proof=load(p/'execution-provenance.json')
    for n,h in proof['files'].items(): assert sha(p/n)==h,n
    for n,h in proof['external_inputs'].items(): assert sha(pathlib.Path(n))==h,n
    final=load(p/'FINAL_ISSUE32_RESULTS.json');cases=final['cases'];cal=load(p/'CLOCK_CALIBRATION.json')
    assert final['complete'] and len(cases)==final['unique_cases']==60
    assert not (p/'STOP_FAILURE.json').exists() and (failed/'STOP_FAILURE.json').is_file()
    spec=importlib.util.spec_from_file_location('issue32_final_report',p/'issue32/report.py')
    report=importlib.util.module_from_spec(spec);spec.loader.exec_module(report)
    ns=cal['empirical_ns_per_tick'];names=set();gates=set()
    for a in cases:
        tag=a['case'];assert tag not in names;names.add(tag)
        cfg=tuple(a[k] for k in ('workers','size','sqes','count'))
        assert a['correct'] and a['all_checks_passed'] and a['mismatches']==0
        for suffix,h in a['evidence_sha256'].items(): assert sha(p/(tag+'.'+suffix))==h,tag+':'+suffix
        assert load(p/(tag+'.exit.json'))['exit_code']==0
        cmd=load(p/(tag+'.command.json'));gates.add(cmd['gate'])
        assert cmd['execution_files']==proof['files'] and cmd['calibration_sha256']==sha(p/'CLOCK_CALIBRATION.json')
        g=load(p/cmd['gate']);assert g['selected_state']=='idle' and g['selected_device']==1 and g['probe_exit_rc']==0
        assert sha(p/g['stdout_file'])==g['stdout_sha256'] and sha(p/g['stderr_file'])==g['stderr_sha256']
        assert len(g['cards'])==8 and [x['device'] for x in g['cards']]==list(range(8))
        assert sha(p/cmd['gate'])==a['gate_sha256']
        stats=report.load(p/'validated'/(tag+'.bin'),cfg,a['diag'],ns)
        assert stats==a['stats']
        assert (p/'validated'/(tag+'.bin')).read_bytes()==(p/(tag+'.bin')).read_bytes()
        raw=(p/(tag+'.all-results.raw')).read_bytes()
        assert len(raw)==8192 and raw[cfg[0]*256:]==b'\xff'*(8192-cfg[0]*256)
        rows=[dict(zip(report.FIELDS,r)) for r in report.RECORD.iter_unpack(raw[:cfg[0]*256])]
        assert rows==a['raw_rows'] and all(r['status']==0 for r in rows)
    assert len(gates)==60 and len(list(p.glob('w*.exit.json')))==60
    assert len(list((p/'validated').glob('*.bin')))==60
    assert load(p/'FIRST_RESULTS.json')['case']['case']=='w1-b512-s1-n1-d0-r1'
    groups=[]
    for cfg in report.cases():
        selected=[a for a in cases if tuple(a[k] for k in ('workers','size','sqes','count'))==cfg]
        assert len(selected)==4
        order=[next(a for a in selected if a['diag']==d and a['repetition']==r) for r,d in ((1,0),(1,1),(2,1),(2,0))]
        for earlier,later in zip(order,order[1:]):
            finish=load(p/(earlier['case']+'.exit.json'))['finished_epoch']
            c=load(p/(later['case']+'.command.json'))
            assert load(p/c['gate'])['query_started_epoch']>=finish, 'Pair order violated'
        v={}
        for diag,label in ((0,'baseline'),(1,'diagnostic')):
            rows=[a for a in selected if a['diag']==diag]
            v[label]={k:dict(median=statistics.median(a['stats'][k] for a in rows),
                min=min(a['stats'][k] for a in rows),max=max(a['stats'][k] for a in rows)) for k in rows[0]['stats']}
            bandwidth=[32*cfg[3]*cfg[1]/(a['stats']['e2e']*1000) for a in rows]
            v[label]['payload_GB_s']=dict(median=statistics.median(bandwidth),min=min(bandwidth),max=max(bandwidth))
        delta={k:statistics.median(100*(next(a for a in selected if a['diag']==1 and a['repetition']==r)['stats'][k]/
            next(a for a in selected if a['diag']==0 and a['repetition']==r)['stats'][k]-1) for r in (1,2)) for k in ('wave','issueSpans','e2e')}
        groups.append(dict(config=cfg,metrics=v,paired_perturbation_percent=delta))
    for o in cal['observations']:
        for suffix,h in o['evidence_sha256'].items(): assert sha(p/(o['case']+'.'+suffix))==h
    assert len(cal['observations'])==6
    retained_rr={n:sha(rr/n) for n in ('C1_RESULTS.md','C1_RESULTS.json','C2_RESULTS.md','C2_RESULTS.json',
        'FINAL_RR32_RESULTS.md','FINAL_RR32_RESULTS.json','FINAL_RR32_PROVENANCE.json')}
    assert retained_rr['FINAL_RR32_RESULTS.json']=='5206b73e1718c7f67cf9a415c5404da67487e49331b4e0da39113357c55a5536'
    assert len(list(rr.glob('*.validated.json')))==16
    for f in rr.glob('*.validated.json'):
        a=load(f);assert a['correct'] and a['mismatches']==0
        for n,h in a['evidence_sha256'].items(): assert sha(rr/n)==h,n
    rr_reports={s:load(rr/(s+'_RESULTS.json'))['groups'] for s in ('C1','C2')}
    text=['# rr32 与 issue32 联合结果','','rr32 16 次、修订 issue32 60 次独立运行全部通过；此归档仅做离线复核，没有新增设备任务。',
        '平台：31537 卡1，Ascend950DT，ARM64 A+K，CANN 9.2.T550，驱动25.1.rc3.2；D2D HBM→HBM。',
        '每次正式启动均保存全0–7卡的进程、HBM、时间和返回码，仅卡1空闲时放行；新进程、新队列，预热1 AIV覆盖32活动通道。',
        '未修改生产库或sro/dro；Host C++14、56B入口、256B Result；独立注册纯AIV ELF。','','## rr32 C1/C2','',
        '51200×512B、32通道、每通道1600条，128 SQE批、每通道窗口2；每配置2次。GB/s仅计payload。',
        'SYS_CNT换算沿用rr32原归档经验值；新issue32校准不反向重算或替换rr32记录。','',
        '| 阶段 | 预热/主AIV | GB/s 中位[min,max] | Mpps 中位[min,max] | 稳态ms 中位[min,max] | 预热ms 中位[min,max] |',
        '|---|---|---:|---:|---:|---:|']
    def fmt(x): return '%.6f[%.6f,%.6f]'%(x['median'],x['min'],x['max'])
    for stage,rows in rr_reports.items():
        for a in rows:
            text.append('| %s | %d/%d | %s | %s | %s | %s |'%(stage,a['warm_workers'],a['main_workers'],
                *(fmt(a[k]) for k in ('GB_s','Mpps','steady_ms','prewarm_ms'))))
    text += ['', 'C1：8/32带宽=96.7526%，16/32=98.9081%；C2：warm2/warm1预热总时长=75.7536%。',
        '软件重叠/窗口计数不代表物理瞬时在途或物理核ID。issue32等待最老整波，与rr32跳过阻塞队列的轮转策略不同。',
        '', '## issue32 校准与边界','',
        '当前六点经验拟合 %.12f ns/tick，带截距 %.6f ns，r²=%.12f；官方频率契约未确认。'%(ns,cal['event_intercept_ns'],cal['r_squared']),
        '残差ns：'+str(cal['fit_residual_ns']),
        '每配置2对，顺序off→on / on→off。首例完整校验后复用，60个正式用例无重跑；旧失败版STOP及证据原样保留。',
        '修订kernel逐字段volatile发布、首64B独立清理与MTE2回读，原采样位置/统计口径/校验器不变。回读在计时后，设备事件包含这项成本。',
        '原失败版除start外计时字段为0；修订版60次状态均0且原校验器通过，尚不能据此证明旧异常唯一根因。',
        '全量检查：payload/stride与尾部guard、source和request不变、CommArgs/工作区契约、warm gate、非活跃槽FF、队列收尾、cleanup和exit；完整证据见逐例文件。',
        '首轮与端到端采用max(end)-min(start)式共同墙钟；各核分段只用于加权每批/SQE/数据包成本。两对不能给出百分位或硬件饱和结论。','',
        report.report(p/'validated',ns,2),'','## Payload带宽补充（基线）','',
        '| AIV/B/SQE/每通道条数 | 端到端µs 中位[min,max] | payload GB/s 中位[min,max] |',
        '|---|---:|---:|']
    for g in groups:
        b=g['metrics']['baseline']
        text.append('| %s | %s | %s |'%('/'.join(map(str,g['config'])),fmt(b['e2e']),fmt(b['payload_GB_s'])))
    text += ['', '完整基线及诊断指标的中位/最小/最大、配对扰动、来源和原始报告哈希见FINAL_COMBINED_RESULTS.json。']
    result=dict(complete=True,no_device_work_launched=True,rr32_unique_runs=16,issue32_unique_runs=60,
        issue32_groups=groups,rr32_groups=rr_reports,calibration=cal,execution_provenance=proof,
        rr32_archives={str(rr/n):h for n,h in retained_rr.items()},
        issue32_archives={str(p/n):h for n,h in known.items()},
        original_failure=dict(directory=str(failed),stop_sha256=sha(failed/'STOP_FAILURE.json'),
            raw_sha256=sha(failed/'w1-b512-s1-n1-d0-r1.all-results.raw')),
        audit=dict(all_60_evidence_sets_verified=True,all_60_launch_gates_verified=True,
            paired_order_verified=True,first_case_no_repeat=True,all_status_zero=True,own_live_work=[]))
    (p/'FINAL_COMBINED_RESULTS.md').write_text('\n'.join(text)+'\n',encoding='utf-8')
    save(p/'FINAL_COMBINED_RESULTS.json',result)
    archive={str(p/n):sha(p/n) for n in ('FINAL_COMBINED_RESULTS.md','FINAL_COMBINED_RESULTS.json')}
    print(json.dumps(dict(joint_final_verified=True,no_device_work_launched=True,
        unique_runs=dict(rr32=16,issue32=60),own_live_work=[],
        chinese_report='\n'.join(text),rr32_groups=rr_reports,archive_sha256=archive,
        previous_archive_sha256={**result['rr32_archives'],**result['issue32_archives']}),ensure_ascii=False),flush=True)
