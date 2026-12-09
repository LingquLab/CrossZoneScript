"""Run a pinned full/core-total case, validate clock/traffic evidence and retain only final traces."""
import concurrent.futures
from collections import Counter
import struct
import hashlib
import json
import os
import signal
from pathlib import Path
import statistics
import subprocess
import sys

root=Path(sys.argv[1]);index=int(sys.argv[2]);bs=int(sys.argv[3]);revision=sys.argv[4]
assert bs==32
attempt=int(sys.argv[5]) if len(sys.argv)>5 else 1
suffix=f'-attempt{attempt}' if attempt>1 else ''
mode=sys.argv[8]
harness=sys.argv[9] if len(sys.argv)>9 else revision
marker=root/'.ubx-test-harness-revision'
if marker.is_file(): assert marker.read_text().strip()==harness
assert mode in ('full','core-total')
output=root/(f'results-bs{bs}-{mode}'+suffix)
runner=root/'operator/dispatch/dispatch-release/tests/hardware/run_dispatch_node.py'
read_only=len(sys.argv)>6 and sys.argv[6]=='recover'
if not read_only:
    assert not output.exists(),'Read prior result before replaying this case'
    def idle(i):
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=10)
        return p.returncode==0 and 'No process in device.' in p.stdout
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        assert all(pool.map(idle,range(16))),'NPU occupied or probe indeterminate'
    port_base=int(sys.argv[7]) if len(sys.argv)>7 else 22000
    port=port_base+(32,64,128,256).index(bs)*(600 if port_base==22000 else 1000)
    command=['python3',str(runner),'--host-index',str(index),'--local-ranks','16','--devices',*map(str,range(16)),
             '--nics',*[f'hrn5_{i//2}' for i in range(16)],'--coordinator',sys.argv[10],'--port',str(port),
             '--build',str(root/'build'),'--output',str(output),'--bs',str(bs),'--tick-hz','1000000000',
             '--revision',revision,'--profile-mode',mode,'--measured','50','--clock-install',str(root/'clock-install')]
    with (root/f'bs{bs}-{mode}{suffix}-controller.log').open('wb') as log:
        p=subprocess.Popen(command,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        try:
            (root/'active-case.json').write_text(json.dumps(dict(pid=p.pid,bs=bs,mode=mode,revision=revision,output=str(output))),encoding='utf-8')
            p.wait(timeout=800)
        except subprocess.TimeoutExpired:
            # Only this controller and its own workers/calibrators share this new process group.
            os.killpg(p.pid,signal.SIGTERM)
            try: p.wait(timeout=8)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=8)
            raise
    assert p.returncode==0,'Read controller and rank logs before retrying'
else:
    sys.path.insert(0,str(root/'operator/dispatch/dispatch-release/tests/hardware'))
    from run_dispatch_node import load_case,verify_rank
    from clock_results import prepare_host
    case_dir=root/'operator/dispatch/dispatch-release/testcase/ep32-full'
    manifest,case,expected=load_case(case_dir,bs,16)
    verified=[]
    for node in range(index*16,(index+1)*16):
        verified.append(verify_rank(output/f'rank{node}',node,bs,revision,case,expected,list(range(32)),
                                   measured=50,clock_aligned=True,profile_mode=mode))
    result=dict(revision=revision,ep_size=32,local_ranks=16,host_index=index,barrier_only=False,
                statistics_enabled=True,kernel_profile_enabled=True,profile_mode=mode,stage_details_enabled=mode=='full',
                warmup=10,measured=50,clock_aligned=True,route_distribution='source_plan_v1',passed=True,ranks=verified,
                device_bindings=[dict(node=index*16+i,device=i,nic=f'hrn5_{i//2}') for i in range(16)])
    (output/'host-result.json').write_text(json.dumps(result),encoding='utf-8')
    members=prepare_host(output)
    (output/'archive-members.json').write_text(json.dumps(members),encoding='utf-8')
result=json.loads((output/'host-result.json').read_text())
assert result['passed'] and result['clock_aligned'] and result['profile_mode']==mode
assert result['measured']==50 and result['warmup']==10 and result['revision']==revision
assert len(result['ranks'])==16
sys.path.insert(0,str(runner.parent))
from clock_results import corrected_entry,schedule_targets
ranks=[];rounds={};traces=[];mte_counts=[]
verify_control_cq_tail=len(sys.argv)>11 and sys.argv[11]=='1'
control_cq_checks=0
source_bytes=(root/'operator/dispatch/dispatch-release/testcase/ep32-full'/f'bs{bs}'/'expert_ids.bin').read_bytes()
assert len(source_bytes)==32*bs*8*4
source_routes=struct.unpack('<'+'I'*(32*bs*8),source_bytes)

def expected_mte(rank,core,local):
    workers=24
    if core>=workers: return 0
    count=bs//workers+int(core<bs%workers)
    first=core*(bs//workers)+min(core,bs%workers)
    source=rank if local else rank^16
    paired=source^2
    server=rank//16;lane=rank%16
    result=0
    for token in range(first,first+count):
        first_hop=False
        for k in range(8):
            destination=source_routes[(source*bs+token)*8+k]//12
            if destination//16!=server: continue
            destination%=16
            two_hop=(destination&2)!=(lane&2) and destination//4!=lane//4
            if two_hop: first_hop=True
            else: result+=1
        result+=int(first_hop)
        for k in range(8):
            destination=source_routes[(paired*bs+token)*8+k]//12
            if destination//16!=server: continue
            destination%=16
            if (destination&2)!=((lane^2)&2) and destination//4!=(lane^2)//4: result+=1
    return result

for d in sorted(output.glob('rank*'),key=lambda p:int(p.name[4:])):
    rows=[json.loads(line) for line in (d/'rounds.jsonl').read_text().splitlines()]
    model=json.loads((d/'clock-models.json').read_text())
    targets=schedule_targets(model)
    assert len(rows)==len(targets)==60
    values=[]
    for row in rows:
        assert row['verified'] and row['clock_aligned'] and row['profile_mode']==mode
        assert row['revision']==revision and len(row['cores'])==56
        assert all(c['profile']['status']==0 and c['profile'].get('dropped',0)==0 for c in row['cores'])
        if row['warmup']: continue
        starts=[corrected_entry(model,c['profile']['start']) for c in row['cores']]
        ends=[corrected_entry(model,c['profile']['end']) for c in row['cores']]
        duration=float((max(ends)-min(starts))/1000)
        values.append(duration)
        rounds.setdefault(row['round'],[]).append({'rank':row['rank'],'duration_us':duration,'acl_us':row['dispatch_kernel_us'],
            'target':row['clock_target'],'start':str(min(starts)),'end':str(max(ends))})
    assert len(values)==50
    raw=(d/'dispatch.last.trace.json').read_bytes();trace=json.loads(raw)
    trace['metadata']['test_harness_revision']=harness
    raw=json.dumps(trace,separators=(',',':')).encode()
    (d/'dispatch.last.trace.json').write_bytes(raw)
    assert trace['metadata']['source_plan_protocol']=='source_plan_v1'
    assert trace['metadata']['receiver_schedule']=='count_prefix_sources_v1'
    assert trace['metadata']['revision']==revision and trace['metadata']['round']==59 and trace['metadata']['clock_aligned']
    if trace['metadata'].get('source_plan_frame_layout')=='actual_tokens_v1':
        lengths=[128+64*(bs//24+int(core<bs%24)) for core in range(24)]
        assert trace['metadata']['source_plan_frame_lengths']==lengths
        assert trace['metadata']['source_plan_frame_bytes']==max(lengths)
        assert trace['metadata']['source_plan_slot_bytes']==1152
        assert trace['metadata']['source_plan_wire_bytes']==2*sum(lengths)

    if verify_control_cq_tail:
        timed=[e for e in trace['traceEvents'] if e.get('ph')=='X']
        completions=[e for e in timed if e['name']=='rdma_control_completion_wait']
        assert Counter(e['tid'] for e in completions)=={core:1 for core in (*range(24),*range(40,56))}
        for completion in completions:
            core=completion['tid']
            drain_name='send_completion_wait' if core<24 else 'final_output_drain'
            drains=[e for e in timed if e['tid']==core and e['name']==drain_name]
            syncs=[e for e in timed if e['tid']==core and e['name']=='local_sync']
            assert drains and len(syncs)==1
            assert max(e['ts']+e['dur'] for e in drains)<=completion['ts']+1e-6, f'CQ before payload drain rank={model["rank"]} core={core}'
            assert completion['ts']+completion['dur']<=syncs[0]['ts']+1e-6, f'CQ after round sync rank={model["rank"]} core={core}'
            control_cq_checks+=1
    if mode=='full':
        actual=Counter((event['tid'],event.get('args',{}).get('forwarding_source','rdma'))
            for event in trace['traceEvents'] if event.get('ph')=='X' and event.get('name')=='send_mte3_issue')
        for core in range(24):
            for local in (False,True):
                phase='local' if local else 'rdma'
                expected=expected_mte(model['rank'],core,local)
                assert actual[core,phase]==expected, f'MTE issue count mismatch rank={model["rank"]} core={core} phase={phase} actual={actual[core,phase]} expected={expected}'
                mte_counts.append({'rank':model['rank'],'core':core,'phase':phase,'writes':expected})
    traces.append({'rank':model['rank'],'file':str(d/'dispatch.last.trace.json'),'sha256':hashlib.sha256(raw).hexdigest()})
    ranks.append({'rank':model['rank'],'mean_us':statistics.mean(values),'min_us':min(values),'max_us':max(values)})
artifacts={p:hashlib.sha256((root/'build'/p).read_bytes()).hexdigest() for p in
           ('ubx_dispatch_ep32.o','ubx_dispatch_round_barrier.o','libubx_dispatch_host.so','ubx_dispatch_hardware_ep32','ubx_clock_wait.o')}
summary={'test_harness_revision':harness,'host_index':index,'bs':bs,'revision':revision,'output':str(output),'passed':True,'warmup':10,'measured':50,
         'clock_aligned':True,'profile_mode':mode,'trace_round':59,'ranks':ranks,'rounds':rounds,'traces':traces,'artifacts':artifacts,'mte_issue_counts':mte_counts,'mte_counts_verified':mode=='full','control_cq_tail_verified':verify_control_cq_tail,'control_cq_checks':control_cq_checks,
         'source_plan_frame_layout':trace['metadata'].get('source_plan_frame_layout'),
         'source_plan_wire_bytes':trace['metadata'].get('source_plan_wire_bytes'),
         'source_plan_frame_lengths':trace['metadata'].get('source_plan_frame_lengths')}
(output/'case-summary.json').write_text(json.dumps(summary),encoding='utf-8')
print(json.dumps({'host_index':index,'bs':bs,'passed':True,'output':str(output),'trace_count':len(traces),'rank_means_us':[r['mean_us'] for r in ranks]},separators=(',',':')))
