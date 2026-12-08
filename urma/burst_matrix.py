"""固定 burst-ready 八项的命令和结果校验；使用独立分支的二进制及原始10＋10轮。"""
import json
import math
import statistics
from pathlib import Path

REVISION='a54e016c952ad864da004ed8cbf51afd4aa8a45b'


def cases():
    return {f'h5120-bs256-write-bf16-{mode}-p{pack}-t10us-w0-j16_16-bs256ready':
            dict(bs=256,hidden=5120,row_bytes=10240,pack=pack,group_mode=mode,
                 six=16,two=16,pause_us=10,wait_stages=0,mesh_transport='urma',
                 warmup=10,samples=10,ready_us=[0,10,20],ready_tokens=[256,256,1024])
            for mode in ('flat64p','group32p_nodrain') for pack in (1,2,3,4)}


def commands(root, name, node, port, seed):
    spec=cases()[name];root=Path(root)
    return [[str(root/'build/urma_sgl/urma_bench'),str(rank),'64',str(device),'256',str(spec['pack']),'16',
             'write','single','clos_fullmesh','peer','direct','16','16','0',
             str(root/'build/urma_sgl/urma_coalesce_kernel.o'),'--bs256-ready-matrix','5120',str(spec['pack']),
             '256','10','0',spec['group_mode'],'bf16']
            for device,rank in enumerate(range(node*8,(node+1)*8))]


def validate(root, output, name, node):
    import sys
    sys.path.insert(0,str(Path(root)/'source/tools/urma_coalesce_bench'))
    import run_stage_merge as stage
    assert name in cases()
    output=Path(output);errors=[]
    for rank in range(node*8,(node+1)*8):
        path=output/f'rank{rank}.log';lines=path.read_text(errors='replace').splitlines() if path.is_file() else []
        errors.extend({'rank':rank,'message':line[:300]} for line in lines if line.startswith('FAIL '))
        if lines.count(f'URMA_CASE_PASS key={name} rank={rank} warmup=10 samples=10')!=1:
            return dict(cases=[name],passed_cases=[],failed_cases=[name],batch_complete=False,errors=errors)
        if lines.count(f'PASS_BATCH rank={rank} cases=1 warmup=10 samples=10')!=1:
            return dict(cases=[name],passed_cases=[],failed_cases=[name],batch_complete=False,errors=errors)
    result=dict(cases=[name],passed_cases=[name],failed_cases=[],batch_complete=True,errors=errors,metrics={})
    if node==0:
        records=stage.parse_batch_log(output/'rank0.log');assert set(records)=={name}
        rec=records[name]
        assert len(rec['samples'])==len(rec['traces'])==10 and len(rec['ledger'])==64,'INCOMPLETE_BURST_SAMPLES'
        for sample,trace in zip(rec['samples'],rec['traces']):
            assert len(sample)==len(trace)==64
            assert all(math.isfinite(x) and x>0 for x in sample),'INVALID_BURST_TIMING'
            assert all(len(t)==4 and t[0]>0 and t[1]>0 and all(math.isfinite(x) and x>=0 for x in t) for t in trace),'INVALID_BURST_TRACE'
        assert all(len(r)==15 and all(isinstance(x,int) and x>=0 for x in r) for r in rec['ledger'])
        rows=stage.summarize_records(records);assert len(rows)==1
        ledger=rec['ledger'];clos=sum(r[0]+r[1] for r in ledger);mesh=sum(r[2] for r in ledger)
        assert clos+mesh==64*1512*10240,'BURST_PAYLOAD_MISMATCH'
        times=[max(x) for x in rec['samples']];p50=statistics.median(times)
        metrics=dict(p50_us=p50,mean_us=statistics.mean(times),
                     bandwidth_gb_s_per_rank={plane:{'p50':statistics.median(b/(t*1000)/64 for t in times)}
                                              for plane,b in [('clos',clos),('fullmesh',mesh),('total',clos+mesh)]},
                     payload_bytes=dict(clos=clos,fullmesh=mesh,total=clos+mesh),
                     clos_transport_bytes=dict(urma=clos,mem=0),mesh_transport_bytes=dict(urma=mesh,mem=0),
                     stage_summary=rows[0],rounds=rec['samples'],traces=rec['traces'],ledger=ledger)
        result['metrics'][name]=metrics
        (output/'result.json').write_text(json.dumps(dict(case=name,config=cases()[name],**metrics),indent=2))
    return result
