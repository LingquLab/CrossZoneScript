"""Normalize only lossless EID/port representations into task-local rootinfo."""
from pathlib import Path
import json,ipaddress,re,hashlib
root=Path('/home/ma-user/work/pr252-b12d6fac/ma-0')
source=Path('/etc/hccl_rootinfo.json');original=source.read_bytes();data=json.loads(original)
changes=[];records=[]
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
    visit(data)
    assert len(data.get('rank_list',[]))==8
    destination=root/'rootinfo-normalized.json'
    destination.write_text(json.dumps(data,indent=2))
    assert source.read_bytes()==original
    result.update(status='normalized',destination=str(destination),changes=changes,addressRecords=records,sourceUnchanged=True)
except Exception as error:result.update(status='failed',errorClass=type(error).__name__,detail=str(error)[:1200],addressRecords=records)
(root/'topology-normalization-result.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
raise SystemExit(0 if result['status']=='normalized' else 1)
