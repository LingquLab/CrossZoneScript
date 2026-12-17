"""Prepare one-capacity sequential BS scans without changing the operator or current deployment."""
from pathlib import Path

from plan import MAIN, REV, SIZES, matrix


def batches(completed):
    """completed keys include capacity: group/bsN/capN; never mix capacity512 baselines."""
    done=set(completed)
    result=[]
    ordered=[1024,32,64,128,256,512]
    for session,kind,revision in [('main_before','main',MAIN),('candidate','candidate',REV),('main_after','main',MAIN)]:
        for group,env,allowed in matrix(session):
            for capacity in [1024,512]:
                sizes=[bs for bs in ordered if bs in allowed and (1024 if bs>512 else 512)==capacity and f'{group}/bs{bs}/cap{capacity}' not in done]
                if sizes:result.append(dict(id=group+'_cap'+str(capacity)+'_scan',kind=kind,revision=revision,group=group,env=env,
                                            capacity=capacity,sizes=sizes,variants=[dict(group=group,env=env)],capture_timer1=False))
    return result


def worker_source(here=None):
    here=Path(here) if here is not None else Path(__file__).resolve().parent
    source=(here/'split_worker.py').read_text()
    old="bs=cfg['bs'];capacity=1024 if bs>512 else 512"
    assert source.count(old)==1
    source=source.replace(old,"sizes=cfg['sizes'];capacity=cfg['capacity']\n    assert capacity in [512,1024] and sizes and len(sizes)==len(set(sizes)) and all(bs in [32,64,128,256,512,1024] and (1024 if bs>512 else 512)==capacity for bs in sizes)\n    assert len(cfg['variants'])==1 and not cfg.get('capture_timer1',False)\n    bs=sizes[0]")
    source=source.replace("complete=False,cases=[],traces=[],timing_retries=[],stage='constructing',moe_roots=1)","complete=False,cases=[],traces=[],timing_retries=[],stage='constructing',moe_roots=1,sizes=sizes)")
    begin=source.index('        inputs={};references={};expected={}')
    end=source.index("        record['complete']=True;save('COMPLETE');dist.barrier(group)",begin)
    body=source[begin:end]
    old="        align=ClockAlign(group,500000);record['ready_seconds']=time.monotonic()-started"
    assert body.count(old)==1
    body=body.replace(old,"        record.setdefault('ready_seconds',time.monotonic()-started)")
    prefix="        align=ClockAlign(group,500000)\n        for bs in sizes:\n            record['bs']=bs\n"
    source=source[:begin]+prefix+'\n'.join('    '+line if line else '' for line in body.splitlines())+'\n'+source[end:]
    source=source.replace("bs=bs,capacity=capacity,env=dict(env)","bs=bs,capacity=capacity,env=dict(env),execution_mode='one_config_same_capacity_scan'")
    compile(source,'capacity1024-scan-worker','exec')
    return source


def runtime_source(here=None):
    """CPU-prepared controller preserving common idle gate, ownership and record-only monitoring."""
    here=Path(here) if here is not None else Path(__file__).resolve().parent
    import split_run
    source=split_run.source(here)
    old="bs=JOB['bs'],variants=JOB['variants'],"
    assert source.count(old)==1
    source=source.replace(old,"bs=JOB['sizes'][0],sizes=JOB['sizes'],capacity=JOB['capacity'],variants=JOB['variants'],")
    source=source.replace("r['bs']==JOB['bs']","r['sizes']==JOB['sizes'] and r['capacity']==JOB['capacity']")
    begin=source.index("            for variant in JOB['variants']:")
    end=source.index("            report['all_ranks_complete']",begin)
    body=source[begin:end]
    body=body.replace("for variant in JOB['variants']:","for variant in JOB['variants']:\n                for bs in JOB['sizes']:",1)
    lines=body.splitlines()
    body='\n'.join(lines[:2]+['    '+line for line in lines[2:]])+'\n'
    body=body.replace("JOB['bs']","bs")
    body=body.replace("capacity=1024 if bs>512 else 512","capacity=JOB['capacity']")
    body=body.replace("c['group']==name)","c['group']==name and c['bs']==bs)")
    source=source[:begin]+body+source[end:]
    source=source.replace("len(report['results'])==len(JOB['variants'])","len(report['results'])==len(JOB['variants'])*len(JOB['sizes'])")
    source=source.replace("execution_mode='one_bs_one_moe_root'","execution_mode='one_config_same_capacity_scan'")
    compile(source,'capacity1024-scan-controller','exec')
    return source
