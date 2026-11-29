"""Normalize only lossless EID/port representations into task-local rootinfo."""
from pathlib import Path
import json,ipaddress,re,hashlib
root=Path('/home/ma-user/work/pr252-b12d6fac/ma-0')
source=Path('/etc/hccl_rootinfo.json');original=source.read_bytes();data=json.loads(original)
changes=[];records=[]

def filter_ipv4(value,path=''):
    if isinstance(value,dict):
        for key,item in list(value.items()):
            if key=='rank_addr_list':
                assert isinstance(item,list)
                kept=[]
                for i,entry in enumerate(item):
                    addr=entry['addr']
                    assert isinstance(addr,str)
                    if not re.fullmatch('[0-9a-fA-F]{32}',addr) and ipaddress.ip_address(addr).version==4:
                        changes.append({'path':path+'.rank_addr_list[%d]'%i,'change':'omit-IPv4-entry-from-EID-fixture','addrType':entry.get('addr_type')})
                    else:kept.append(entry)
                value[key]=kept
            else:filter_ipv4(item,path+'.'+key)
    elif isinstance(value,list):
        for i,item in enumerate(value):filter_ipv4(item,path+'[%d]'%i)

def objects(value,key):
    if isinstance(value,dict):
        if key in value:yield value
        for item in value.values():yield from objects(item,key)
    elif isinstance(value,list):
        for item in value:yield from objects(item,key)
def visit(value,path=''):
    if isinstance(value,dict):
        if 'addr' in value:
            addr=value['addr'];ports=value.get('ports')
            record={'path':path,'addrType':type(addr).__name__,'addrLength':len(addr) if isinstance(addr,str) else None,'keys':list(value),'portsType':type(ports).__name__,'portElementTypes':sorted(set(type(p).__name__ for p in ports)) if isinstance(ports,list) else []}
            records.append(record)
            assert isinstance(addr,str) and isinstance(ports,list),record
            if not re.fullmatch('[0-9a-fA-F]{32}',addr):
                parsed=ipaddress.IPv6Address(addr)
                value['addr']=parsed.packed.hex()
                assert ipaddress.IPv6Address(bytes.fromhex(value['addr']))==parsed
                changes.append({'path':path+'.addr','change':'IPv6-text-to-identical-16-byte-hex'})
            assert all(isinstance(p,str) or type(p) is int for p in ports),record
            if any(type(p) is int for p in ports):
                value['ports']=[str(p) for p in ports];changes.append({'path':path+'.ports','change':'integer-port-labels-to-decimal-strings'})
        for key,item in value.items():visit(item,path+'.'+key)
    elif isinstance(value,list):
        for i,item in enumerate(value):visit(item,path+'[%d]'%i)
result={'source':str(source),'sourceSha256':hashlib.sha256(original).hexdigest()}
try:
    filter_ipv4(data)
    visit(data)
    assert len(data.get('rank_list',[]))==8
    old=json.loads(original);ports={};counts=[]
    for rank in data['rank_list']:
        addresses=list(objects(rank,'addr'))
        old_rank=next(r for r in old['rank_list'] if r['device_id']==rank['device_id'])
        old_eids=[e for e in objects(old_rank,'addr') if re.fullmatch('[0-9a-fA-F]{32}',e['addr'])]
        assert addresses==old_eids,'all original EIDs, ports and ordering must be preserved'
        flat=[p for e in addresses for p in e['ports']]
        local=int(rank['local_id'])
        assert addresses and len(flat)==len(set(flat)) and local not in ports
        ports[local]=set(flat);counts.append(len(addresses))
    assert len(set(counts))==1
    topology=Path(data['topo_file_path']);topo_bytes=topology.read_bytes();covered=0
    for edge in objects(json.loads(topo_bytes),'local_a'):
        if 'local_b' not in edge:continue
        a,b=int(edge['local_a']),int(edge['local_b'])
        if a in ports and b in ports:
            assert set(edge['local_a_ports'])<=ports[a] and set(edge['local_b_ports'])<=ports[b],'topology port lost'
            covered+=1
    assert covered>0 and topology.read_bytes()==topo_bytes
    destination=root/'rootinfo-eid-only.json'
    destination.write_text(json.dumps(data,indent=2))
    assert source.read_bytes()==original
    result.update(status='normalized',destination=str(destination),changes=changes,eidCounts=counts,topologyEdgesCovered=covered,sourceUnchanged=True,topologySha256=hashlib.sha256(topo_bytes).hexdigest())
except Exception as error:result.update(status='failed',errorClass=type(error).__name__,detail=str(error)[:1200],addressRecords=records)
(root/'topology-eid-fixture-result.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
raise SystemExit(0 if result['status']=='normalized' else 1)
