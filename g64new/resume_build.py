"""Continue after a pre-build interface-selection stop, using saved health."""
from connection import *
import sys
metadata=json.loads((evidence/'health.json').read_text())
assert len(metadata)==8
nic=args['nic']
assert re.fullmatch('[A-Za-z0-9_.:-]+',nic)
ips=[]
for i,node in enumerate(metadata):
    assert node['hostname']==names[i]
    assert len(node['health'])==8 and all(re.search(r'\|\s*OK\s*\|',line) for line in node['health'])
    matching=[addr['local'] for interface in node['interfaces'] if interface['ifname']==nic for addr in interface.get('addr_info',[]) if addr.get('scope')=='global']
    assert len(matching)==1
    ips.append(matching[0])
assert len(set(ips))==8
(evidence/'runtime-network.json').write_text(json.dumps(dict(nic=nic,rank0_ip=ips[0],worker_ips=ips),indent=2))
(evidence/'build-args.json').write_text(json.dumps(args))
print(json.dumps(dict(health='saved PASS',nodes=8,cards=64,nic=nic,worker_ips=ips)),flush=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'prepare.py'),'--args-file',str(evidence/'build-args.json')],check=True)
