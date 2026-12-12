"""Locate the stopped benchmark stage and run an accelerator-free launcher control."""
import json
import shlex
from connection import connect, inputs
from dispatch_run import ROOT

NODE = r"""
import json,re,sys
from collections import Counter
from pathlib import Path
root=Path(sys.argv[1])
rank_base=int(sys.argv[2])*8
def stage_info(output,batch):
    path=root/output/'mem_split'/'batches'/batch
    status=Counter()
    phases=Counter()
    rank0={}
    for rank in range(rank_base,rank_base+8):
        p=path/('rank%d.log'%rank)
        if not p.is_file():
            status['missing_log']+=1
            continue
        lines=p.read_text(errors='replace').splitlines()
        status['logs']+=1
        status['nonempty']+=bool(lines)
        for label,needle in [('comm_init','tilexrcomminit'),('case_begin','urma_case_begin '),
                             ('traffic','urma_traffic '),('sample','urma_sample '),
                             ('case_pass','urma_case_pass '),('case_fail','urma_case_fail ')]:
            if any(needle in line.lower() for line in lines):
                phases[label]+=1
        if rank==0:
            beginnings=[line.split(' ',1)[1] for line in lines if line.startswith('URMA_CASE_BEGIN ')]
            rank0={'last_case_started':beginnings[-1:] ,'sample_lines':sum(l.startswith('URMA_SAMPLE ') for l in lines),
                   'fail_lines':[l[:160] for l in lines if l.startswith(('FAIL ','URMA_CASE_FAIL '))][-2:]}
    return {'status':dict(status),'rank_milestones':dict(phases),'rank0':rank0}
def folders(output):
    return sorted((root/output/'mem_split'/'batches').glob('*/cases.tsv'))
def for_target(output):
    candidates=[p for p in folders(output) if any('row10240-' in key and '-mesh_all_mem_chunk6400-' in key and '-bs64-' in key
                                              for key in p.read_text().splitlines())]
    return stage_info(output,candidates[0].parent.name) if len(candidates)==1 else {'candidate_count':len(candidates)}
report={'last_attempt':for_target('results-complete'),'previous_attempt':for_target('results-final')}
if rank_base==0:
    controls=[]
    base=root/'results-final'/'mem_split'
    for p in base.glob('*/result.json'):
        if not ('row10240-' in p.parent.name and ('-bs64-' in p.parent.name and '-mesh_all_mem_chunk6144-' in p.parent.name or
            '-bs32-' in p.parent.name and '-mesh_all_mem_chunk6400-' in p.parent.name)):
            continue
        record=json.loads(p.read_text())
        controls.append({k:record[k] for k in ('world','samples','warmup') }|{'name':p.parent.name,'rounds':len(record['rounds'])})
    report['existing_controls']=controls
print(json.dumps(report))
"""

JUMP = r"""
from concurrent.futures import ThreadPoolExecutor
import json,sys,uuid
from pathlib import Path
from dispatch_cluster import ROOT,read_nodes,remote,run_node_phase
probe=json.loads(sys.stdin.readline())
nodes=read_nodes()
output='diagnosis-'+uuid.uuid4().hex[:10]
def inspect(item):
    i,node=item
    return json.loads(remote(node,['python3','-B','-',ROOT,str(i)],input=probe.encode(),capture_output=True,timeout=25).stdout)
def control(node):
    # Same node launcher and CANN environment; sleep reads no TileXR code or NPU.
    rc=run_node_phase(node,output,'host-only',['/usr/bin/sleep','12'])
    path=ROOT/output/'launcher/host-only'
    script='import json,sys; from pathlib import Path; p=Path(sys.argv[1]); print(json.dumps(dict(exit=int((p/"exit").read_text()),elapsed=round((p/"exit").stat().st_mtime-(p/"pid").stat().st_mtime,2))))'
    result=json.loads(remote(node,['python3','-c',script,path],capture_output=True).stdout)
    assert result['exit']==rc
    return result
with ThreadPoolExecutor(max_workers=8) as pool:
    stages=list(pool.map(inspect,enumerate(nodes)))
    controls=list(pool.map(control,nodes))
print(json.dumps({'control':'same node launcher, /usr/bin/sleep 12','timings':controls,'stages':stages}))
"""

def main():
    args,_=inputs()
    runner='cd "$1" && python3 -B -c "$2"'
    command=shlex.join(['bash','-c',runner,'nightly-diagnosis',ROOT,JUMP])
    with connect(args) as jump:
        jump.get_transport().set_keepalive(20)
        stdin,stdout,stderr=jump.exec_command(command,timeout=100)
        stdin.write(json.dumps(NODE)+'\n')
        stdin.channel.shutdown_write()
        data=stdout.read()
        rc=stdout.channel.recv_exit_status()
        if rc:
            raise RuntimeError("Diagnostic could not collect the eight node receipts: "+
                               stderr.read().decode(errors='replace').splitlines()[-1][:220])
        report=json.loads(data)
        if len(report['stages'])!=8 or len(report['timings'])!=8:
            raise RuntimeError("Incomplete control or rank evidence")
        print(json.dumps(report))
if __name__=="__main__":
    main()
