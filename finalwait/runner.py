#!/usr/bin/env python3
"""Paired hardware comparison with complete evidence and no replay."""
import fcntl
import json
import math
import os
import pathlib
import statistics
import struct
import sys
import time
import support

P=pathlib.Path(__file__).resolve().parent
save=support.save
sha=support.sha

def parser():
    return support.module()

def validate(tag,mode,size,rep,ns):
    assert json.loads((P/(tag+'.exit.json')).read_text())['exit_code']==0
    a=json.loads((P/(tag+'.result.json')).read_text())
    assert all(a[k]==v for k,v in dict(workers=32,size=size,sqes=128,count=1600,diag=0,total_requests=51200).items())
    assert all(a[k] is True for k in ('correct','all_checks_passed','first_packet_retained','physical_core_ids_not_sampled'))
    assert a['mismatches']==0 and math.isclose(a['calibrated_ns_per_tick'],ns,rel_tol=1e-12)
    m=parser();window=2 if mode=='w2' else 13
    stats=m.load(P/(tag+'.bin'),(32,size,128,1600),0,ns,window)
    raw=(P/(tag+'.all-results.raw')).read_bytes()
    assert len(raw)==8192 and raw==(P/(tag+'.bin')).read_bytes()
    rows=[dict(zip(m.FIELDS,r)) for r in m.RECORD.iter_unpack(raw)]
    assert all(r['status']==0 and r['peak']==window and r['posted']==r['retired']==13 for r in rows)
    start=min(r['start'] for r in rows)
    stats['all_submitted_us']=(max(r['lastIssue'] for r in rows)-start)*ns/1000
    stats['wait_sum_us']=sum(r['wait'] for r in rows)*ns/1000
    stats['GB_s']=51200*size/(stats['e2e']*1000)
    stats['Mpps']=51200/stats['e2e']
    assert a['first_wave_ticks']==max(r['firstEnd'] for r in rows)-start
    assert a['e2e_ticks']==max(r['end'] for r in rows)-start
    warm=(P/(tag+'.warm.raw')).read_bytes()
    assert len(warm)==2048 and warm[64:]==b'\xff'*1984
    wr=struct.unpack('<4Q8I',warm[:64])
    assert 0<wr[0]<wr[1] and wr[6]==32 and all(wr[i]==0 for i in (2,3,4,5,7,8,9,10,11))
    assert (P/(tag+'.before.workspace.raw')).read_bytes()==(P/(tag+'.afterwarm.workspace.raw')).read_bytes()
    queues=json.loads((P/(tag+'.queues.json')).read_text());assert len(queues)==32
    markerraw=(P/(tag+'.completion-markers.raw')).read_bytes() if mode=='final' else None
    if markerraw is not None: assert len(markerraw)==32*13*128
    for i,q in enumerate(queues):
        assert q['channel']==i and q['depth']==2049 and q['outstanding']==0
        assert q['final_head']==q['final_tail']==(q['initial_tail']+1613)%q['depth']
        assert q['final_task_id']==(q['initial_task_id']+1613)&65535
        gen=q['initial_generation']
        for batch in range(13):
            gen=((gen+1)&0xffffffff) or 1
            if markerraw is not None:
                off=(i*13+batch)*128
                expected=struct.pack('<I',gen)+b'\0'*60
                assert markerraw[off:off+128]==expected*2
        assert gen==q['final_generation']
    cmd=json.loads((P/(tag+'.command.json')).read_text())
    binary='baseline.bin' if mode=='w2' else 'kernel.bin'
    host='host' if mode=='w2' else 'final-host'
    assert cmd['argv']==[str(P/host),str(P/'warm.bin'),str(P/binary),'32',str(size),'128','1600','0',str(P/tag)]
    assert cmd['execution_files']==support.proof()['files']
    assert cmd['calibration_sha256']==sha(P/'CLOCK_CALIBRATION.json')
    gate=json.loads((P/cmd['gate']).read_text())
    assert gate['selected_state']=='idle' and gate['selected_device']==1 and gate['probe_exit_rc']==0
    for stream in ('stdout','stderr'): assert sha(P/gate[stream+'_file'])==gate[stream+'_sha256']
    suffixes=['bin','all-results.raw','warm.raw','warm.json','before.workspace.raw','afterwarm.workspace.raw',
        'aftermain.workspace.raw','queues.json','result.json','command.json','exit.json','log']
    if mode=='final': suffixes.append('completion-markers.raw')
    a.update(case=tag,mode=mode,repetition=rep,stats=stats,rows=rows,queues=queues,
        expected_wait_calls_per_channel=13 if mode=='w2' else 1,
        all_marker_pairs_verified=416 if mode=='final' else None,
        evidence_sha256={s:sha(P/(tag+'.'+s)) for s in suffixes},gate_sha256=sha(P/cmd['gate']))
    save(P/(tag+'.validated.json'),a)
    return a

def report(results,cal):
    groups=[];pairs=[]
    for size in (512,1024):
        for mode in ('w2','final'):
            rows=[a for a in results if a['size']==size and a['mode']==mode]
            assert len(rows)==3
            metrics={k:dict(median=statistics.median(a['stats'][k] for a in rows),
                min=min(a['stats'][k] for a in rows),max=max(a['stats'][k] for a in rows))
                for k in ('e2e','wave','all_submitted_us','wait_sum_us','GB_s','Mpps','issueSpans')}
            groups.append(dict(size=size,mode=mode,repetitions=3,metrics=metrics))
        ratios=[]
        for rep in (1,2,3):
            b=next(a for a in results if a['size']==size and a['mode']=='w2' and a['repetition']==rep)
            f=next(a for a in results if a['size']==size and a['mode']=='final' and a['repetition']==rep)
            ratios.append(dict(repetition=rep,e2e_ratio=f['stats']['e2e']/b['stats']['e2e'],
                bandwidth_ratio=f['stats']['GB_s']/b['stats']['GB_s']))
            order=(b,f) if rep%2 else (f,b)
            early=json.loads((P/(order[0]['case']+'.exit.json')).read_text())['finished_epoch']
            late=json.loads((P/(order[1]['case']+'.command.json')).read_text())
            assert json.loads((P/late['gate']).read_text())['query_started_epoch']>=early
        pairs.append(dict(size=size,observations=ratios,
            median_e2e_change_percent=100*(statistics.median(r['e2e_ratio'] for r in ratios)-1),
            median_bandwidth_change_percent=100*(statistics.median(r['bandwidth_ratio'] for r in ratios)-1)))
    data=dict(complete=True,unique_cases=12,groups=groups,paired_comparisons=pairs,
        calibration=cal,cases=results,plan=json.loads((P/'PLAN.json').read_text()),
        execution_provenance_sha256=sha(P/'execution-provenance.json'))
    save(P/'FINAL_WAIT_RESULTS.json',data)
    text=['# 全部提交后仅末尾等待：SDMA对照结果','',
        '31537卡1；32 AIV、32通道、每通道1600包、stride4096、反向目的地址。',
        '两模式均13批/通道、1613条SQE/通道、13次门铃/通道，128总SQE批；关闭诊断。',
        '每模式每包长3次，配对顺序W2→Final / Final→W2 / W2→Final，全部新进程新队列。',
        'Final在13批全部发布后，每通道只调用一次BatchWait，等待最后标记；416对独立标记全部逐项校验。',
        '软件peak只表示尚未由软件回收的批数，不是物理在途；等待区间求和不是全核墙钟。',
        '经验时间系数 %.12f ns/tick；截距拟合与残差见JSON。'%cal['empirical_ns_per_tick'],'',
        '| 包长 | 模式 | e2e µs 中位[min,max] | 全部提交 µs 中位[min,max] | GB/s 中位[min,max] | Mpps 中位[min,max] |',
        '|---:|---|---:|---:|---:|---:|']
    def fmt(x): return '%.5f[%.5f,%.5f]'%(x['median'],x['min'],x['max'])
    for g in groups:
        text.append('| %d | %s | %s | %s | %s | %s |'%(g['size'],g['mode'],
            *(fmt(g['metrics'][k]) for k in ('e2e','all_submitted_us','GB_s','Mpps'))))
    for pair in pairs:
        text += ['', '%dB：配对端到端变化%+.3f%%；配对带宽变化%+.3f%%。'%(pair['size'],pair['median_e2e_change_percent'],pair['median_bandwidth_change_percent'])]
    text += ['', '只评价本工作量与队列布局；三对样本不代表百分位或硬件饱和。原issue32历史归档保持不变。']
    (P/'FINAL_WAIT_RESULTS.md').write_text('\n'.join(text)+'\n',encoding='utf-8')
    files={}
    for f in sorted(P.iterdir()):
        if f.is_file() and (f.name.startswith('gate-') or f.name.endswith('.validated.json') or f.name in
            ('FINAL_WAIT_RESULTS.json','FINAL_WAIT_RESULTS.md','CLOCK_CALIBRATION.json','execution-provenance.json')):
            files[f.name]=sha(f)
    save(P/'FINAL_WAIT_PROVENANCE.json',dict(files=files,execution=support.proof()))
    print(json.dumps(dict(complete=True,unique_cases=12,groups=groups,paired_comparisons=pairs,
        report='\n'.join(text),archive_sha256={str(P/n):sha(P/n) for n in
            ('FINAL_WAIT_RESULTS.md','FINAL_WAIT_RESULTS.json','FINAL_WAIT_PROVENANCE.json','CLOCK_CALIBRATION.json')})),flush=True)

def main(stage):
    lock=(P/'run.lock').open('a+');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    assert not (P/'STOP_FAILURE.json').exists(),'Failure latched; no later work'
    support.proof()
    if stage=='CAL': support.calibrate();return
    assert stage=='RUN'
    cal=json.loads((P/'CLOCK_CALIBRATION.json').read_text());assert cal['complete'] and cal['device']==1
    ns=cal['empirical_ns_per_tick'];results=[]
    for rep in (1,2,3):
        for size in (512,1024):
            for mode in (('w2','final') if rep%2 else ('final','w2')):
                tag='%s-b%d-r%d'%(mode,size,rep)
                argv=[str(P/('host' if mode=='w2' else 'final-host')),str(P/'warm.bin'),
                    str(P/('baseline.bin' if mode=='w2' else 'kernel.bin')),'32',str(size),'128','1600','0',str(P/tag)]
                if not support.launch(tag,'RUN',argv,dict(os.environ,ISSUE32_NS_PER_TICK=str(ns))): return
                a=validate(tag,mode,size,rep,ns);results.append(a)
                print(json.dumps(dict(case=tag,correct=True,e2e_us=a['stats']['e2e'],
                    all_submitted_us=a['stats']['all_submitted_us'],GB_s=a['stats']['GB_s'],Mpps=a['stats']['Mpps'])),flush=True)
    assert len(list(P.glob('*.validated.json')))==12
    report(results,cal)

if __name__=='__main__':
    try: main(sys.argv[1])
    except Exception as e:
        if not (P/'STOP_FAILURE.json').exists():
            save(P/'STOP_FAILURE.json',dict(stage=sys.argv[1],error=type(e).__name__+': '+str(e),later_cases_stopped=True))
        print(json.dumps(dict(state='STOP_FAILURE',error=type(e).__name__+': '+str(e))),flush=True)
        sys.exit(1)
