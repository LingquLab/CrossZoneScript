"""One control connection for health; build only after all 64 cards pass."""
from connection import *
from control_fanout import fanout
import base64, ipaddress, sys
identity_probe = "import os,socket,json; print('__G64_IDENTITY__'+json.dumps(dict(hostname=socket.gethostname(),worker_hosts=os.environ.get('VC_WORKER_HOSTS',''))))"
identities=fanout(shlex.join(['python3','-c',identity_probe]),timeout=30,label='initial-node-identity',initialize_hosts=True)
for i,row in enumerate(identities):
    ident=json.loads(base64.b64decode(row['stdout']).decode().rsplit('__G64_IDENTITY__',1)[1])
    assert ident['hostname']==names[i] and job in ident['worker_hosts'], 'node identity mismatch'
probe = r'''
import json, socket, subprocess
print('__G64_HEALTH__'+json.dumps(dict(hostname=socket.gethostname(),npu=subprocess.check_output(['npu-smi','info'],text=True),interfaces=json.loads(subprocess.check_output(['ip','-j','-4','addr'],text=True)),driver=subprocess.check_output(['cat','/usr/local/Ascend/driver/version.info'],text=True))))
'''
rows = fanout(shlex.join(['python3','-c',probe]), timeout=60, label='health-strict-v2')
metadata = []
for i,row in enumerate(rows):
    text = base64.b64decode(row['stdout']).decode()
    d = json.loads(text.rsplit('__G64_HEALTH__',1)[1])
    assert d['hostname'] == names[i], 'worker identity changed'
    health = [line.strip() for line in d['npu'].splitlines() if 'Ascend950' in line]
    assert len(health) == 8 and all(re.search(r'\|\s*OK\s*\|',line) for line in health), 'unhealthy NPU'
    d['health'] = health
    metadata.append(d)
(evidence/'health.json').write_text(json.dumps(metadata,indent=2))
# Select an actual shared private network distinct from management and NPU NICs.
choices=[]
for interface in metadata[0]['interfaces']:
    if interface['ifname'].startswith(('gw_', 'pod-id-')): continue
    if args.get('nic') and interface['ifname'] != args['nic']: continue
    for addr in interface.get('addr_info',[]):
        ip=ipaddress.ip_address(addr['local'])
        if not ip.is_private or ip.is_loopback or ip.is_link_local or str(ip)==hosts[0]: continue
        network=ipaddress.ip_network(str(ip)+'/'+str(addr['prefixlen']),strict=False)
        matching=[]
        for node in metadata:
            peers=[(nic['ifname'],a['local']) for nic in node['interfaces'] for a in nic.get('addr_info',[]) if ipaddress.ip_address(a['local']) in network]
            if len(peers)!=1:break
            matching.append(peers[0])
        if len(matching)==8 and len({p[0] for p in matching})==1 and len({p[1] for p in matching})==8:
            choices.append((interface['ifname'],matching))
assert len(choices)==1, 'ambiguous MPI network; inspect health.json before building'
nic, ips=choices[0]
(evidence/'runtime-network.json').write_text(json.dumps(dict(nic=nic,rank0_ip=ips[0][1],worker_ips=[p[1] for p in ips]),indent=2))
print(json.dumps(dict(health='PASS',nodes=8,cards=64,nic=nic,worker_ips=[p[1] for p in ips])),flush=True)
build_args=dict(args,nic=nic)
(evidence/'build-args.json').write_text(json.dumps(build_args))
subprocess.run([sys.executable,str(Path(__file__).parent/'prepare.py'),'--args-file',str(evidence/'build-args.json')],check=True)
