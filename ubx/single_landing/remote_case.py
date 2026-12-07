"""Run one clock-aligned full-profile case and validate its retained rank records."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys

root=Path(sys.argv[1]);index=int(sys.argv[2]);bs=int(sys.argv[3]);revision=sys.argv[4]
attempt=int(sys.argv[5]) if len(sys.argv)>5 else 1
suffix=f'-attempt{attempt}' if attempt>=3 else ''
output=root/(f'results-bs{bs}'+suffix)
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
             '--nics',*[f'hrn5_{i//2}' for i in range(16)],'--coordinator','90.90.93.188','--port',str(port),
             '--build',str(root/'build'),'--output',str(output),'--bs',str(bs),'--tick-hz','1000000000',
             '--revision',revision,'--profile-mode','full','--measured','50','--clock-install',str(root/'clock-install')]
    with (root/f'bs{bs}{suffix}-controller.log').open('wb') as log:
        p=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=800)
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
                                   measured=50,clock_aligned=True,profile_mode='full'))
    result=dict(revision=revision,ep_size=32,local_ranks=16,host_index=index,barrier_only=False,
                statistics_enabled=True,kernel_profile_enabled=True,profile_mode='full',stage_details_enabled=True,
                warmup=10,measured=50,clock_aligned=True,route_distribution='replicate4',passed=True,ranks=verified,
                device_bindings=[dict(node=index*16+i,device=i,nic=f'hrn5_{i//2}') for i in range(16)])
    (output/'host-result.json').write_text(json.dumps(result),encoding='utf-8')
    members=prepare_host(output)
    (output/'archive-members.json').write_text(json.dumps(members),encoding='utf-8')
result=json.loads((output/'host-result.json').read_text())
assert result['passed'] and result['clock_aligned'] and result['profile_mode']=='full'
assert result['measured']==50 and result['warmup']==10 and result['revision']==revision
assert len(result['ranks'])==16
sys.path.insert(0,str(runner.parent))
from clock_results import corrected_entry,schedule_targets
ranks=[];rounds={};traces=[]
for d in sorted(output.glob('rank*'),key=lambda p:int(p.name[4:])):
    rows=[json.loads(line) for line in (d/'rounds.jsonl').read_text().splitlines()]
    model=json.loads((d/'clock-models.json').read_text())
    targets=schedule_targets(model)
    assert len(rows)==len(targets)==60
    values=[]
    for row in rows:
        assert row['verified'] and row['clock_aligned'] and row['profile_mode']=='full'
        assert row['revision']==revision and len(row['cores'])==56
        assert all(c['profile']['status']==0 and c['profile']['dropped']==0 for c in row['cores'])
        if row['warmup']: continue
        starts=[corrected_entry(model,c['profile']['start']) for c in row['cores']]
        ends=[corrected_entry(model,c['profile']['end']) for c in row['cores']]
        duration=float((max(ends)-min(starts))/1000)
        values.append(duration)
        rounds.setdefault(row['round'],[]).append({'rank':row['rank'],'duration_us':duration,'acl_us':row['dispatch_kernel_us'],
            'target':row['clock_target'],'start':str(min(starts)),'end':str(max(ends))})
    assert len(values)==50
    raw=(d/'dispatch.last.trace.json').read_bytes();trace=json.loads(raw)
    assert trace['metadata']['revision']==revision and trace['metadata']['round']==59 and trace['metadata']['clock_aligned']
    traces.append({'rank':model['rank'],'file':str(d/'dispatch.last.trace.json'),'sha256':hashlib.sha256(raw).hexdigest()})
    ranks.append({'rank':model['rank'],'mean_us':statistics.mean(values),'min_us':min(values),'max_us':max(values)})
artifacts={p:hashlib.sha256((root/'build'/p).read_bytes()).hexdigest() for p in
           ('ubx_dispatch_ep32.o','ubx_dispatch_round_barrier.o','libubx_dispatch_host.so','ubx_dispatch_hardware_ep32','ubx_clock_wait.o')}
summary={'host_index':index,'bs':bs,'revision':revision,'output':str(output),'passed':True,'warmup':10,'measured':50,
         'clock_aligned':True,'profile_mode':'full','trace_round':59,'ranks':ranks,'rounds':rounds,'traces':traces,'artifacts':artifacts}
(output/'case-summary.json').write_text(json.dumps(summary),encoding='utf-8')
print(json.dumps({'host_index':index,'bs':bs,'passed':True,'output':str(output),'trace_count':len(traces),'rank_means_us':[r['mean_us'] for r in ranks]},separators=(',',':')))
