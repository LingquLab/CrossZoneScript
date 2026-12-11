"""Read saved per-QP outcomes and current GID/neighbor metadata; send no packets or NPU work."""
from collections import Counter, defaultdict
import ipaddress
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess

assert socket.gethostname()=='root-184'
root=Path('/root/ubx-ep16-urma-ccfe74629aad')
result={'host':'root@90.90.93.184','hostname':socket.gethostname(),'read_only':True,
        'npu_work_launched':False,'test_packets_sent':0,'saved_cases':[],
        'mapping_scope':'NPU rank pairs share one NIC; physical switch routing is not established',
        'neighbor_scope':'current state only; no neighbor snapshot was taken during the failed warmup'}
for attempt in (7,8,9,10):
    case=root/('bs512-full-rdma31.5-'+str(attempt))
    receipt=json.loads((root/(case.name+'-receipt.json')).read_text())
    provenance=receipt['task_audit_provenance']
    assert provenance['host_sha256']=='99148dd2292c893e48be02b466d5e98885024cb93d836c6ecc0c02b2f91c5def'
    queues={}
    for rank in range(16):
        saved=json.loads((case/f'rank{rank}/round0-queues.json').read_text())
        for values in saved['rows']:
            row=dict(zip(saved['columns'],values));queues[rank,row['worker']]=row
    assert len(queues)==384
    links=defaultdict(Counter);directions=Counter();ranks=defaultdict(Counter)
    for (rank,worker),row in queues.items():
        index=worker%6;peer=rank^((index//2+1)*4+2+index%2)
        link=links[rank//2,peer//2]
        link['queues']+=1;link['software_timeout']+=row['error']==4
        link['late_success_cqe']+=row['error']==4 and row['cq_ready']==1 and row['cq_opcode']==4
        ranks[rank]['queues']+=1;ranks[rank]['software_timeout']+=row['error']==4
        directions[str(row['error'])+'/'+str(queues[peer,worker]['error'])]+=1
    output={'attempt':attempt,'timeout':receipt['qp_timeout_probe'],
            'rank_timeout_counts':[ranks[rank]['software_timeout'] for rank in range(16)],
            'peer_error_pairs':dict(directions),
            'link_columns':['source_nic_index','destination_nic_index','queues','software_timeout','late_success_cqe'],
            'links':[[source,destination,row['queues'],row['software_timeout'],row['late_success_cqe']]
                     for (source,destination),row in sorted(links.items())]}
    result['saved_cases'].append(output)
nic_paths=sorted(Path('/sys/class/infiniband').glob('hrn5_*'))
assert len(nic_paths)==8
gids={};result['current_nics']=[]
for nic in nic_paths:
    path=nic/'ports/1/gids/0'
    gid=ipaddress.IPv6Address(path.read_text().strip())
    gids[nic.name]=str(gid.ipv4_mapped or gid)
ip=shutil.which('ip');assert ip,'iproute2 unavailable'
for nic in nic_paths:
    gid=ipaddress.ip_address(gids[nic.name])
    netdevs=sorted(p.name for p in (nic/'device/net').glob('*'))
    assert len(netdevs)==1
    netdev=netdevs[0]
    completed=subprocess.run([ip,'-j','neigh','show','dev',netdev],capture_output=True,text=True,timeout=8)
    row={'nic':nic.name,'netdev':netdev,'gid0_address_family':gid.version,
         'gid0_link_local':gid.is_link_local,'query_exit_code':completed.returncode}
    kind=nic/'ports/1/gid_attrs/types/0'
    row['gid0_type']=kind.read_text().strip() if kind.is_file() else None
    if completed.returncode==0:
        entries=json.loads(completed.stdout);assert len(entries)<1024
        row['neighbor_entries']=len(entries)
        row['neighbor_state_counts']=dict(Counter('/'.join(entry.get('state',[])) for entry in entries))
        peer_states=[]
        source=int(nic.name.rsplit('_',1)[1])
        peers=sorted({((source*2)^offset)//2 for offset in (6,7,10,11,14,15)})
        for destination in peers:
            expected=gids['hrn5_'+str(destination)]
            states=[entry.get('state',[]) for entry in entries if str(ipaddress.ip_address(entry['dst']))==expected]
            peer_states.append({'destination_nic_index':destination,'neighbor_states':states})
        row['expected_peer_neighbors']=peer_states
    else:
        row['error']=re.sub(r'[\x00-\x1f\x7f]',' ',completed.stderr)[:160]
    result['current_nics'].append(row)
output=json.dumps(result,separators=(',',':'));assert len(output.encode())<20000
(root/'bs512-timeout-cold-path-state.json').write_text(output)
print(output)
