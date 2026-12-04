"""只读核对选定0/1卡的HCCP地址与RDMA GID/uverbs关联，不修改网络或运行算子。"""
import docker_hccp_metadata_inspect as inspector

inspector.REMOTE = r'''
import io,ipaddress,json,re,shutil,socket,struct,subprocess,tarfile
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
runtime='8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa'
receipt=json.loads((root/'.arcvexa/docker-validation'/runtime/'rdma-hrn5-probe.json').read_text())
assert receipt['failed_stage']=='mc2_ep2_smoke' and receipt['owned_container_stopped']
assert receipt['rdma_probe']['opened_devices']==['hrn5_0','hrn5_1']
def command(argv):
    return subprocess.run(argv,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
def clean(line):
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f]','',line)[:400]
p=command(['docker','container','inspect',receipt['container']])
assert p.returncode==0
container=json.loads(p.stdout)[0]
assert container['State']['Status']=='exited' and container['State']['Pid']==0
p=command(['docker','cp',receipt['container']+':/root/ascend/log/debug/plog','-'])
assert p.returncode==0 and len(p.stdout)<=16*1024*1024
addresses={}
with tarfile.open(fileobj=io.BytesIO(p.stdout),mode='r:*') as archive:
    for member in archive.getmembers():
        if not member.isfile() or member.size>2*1024*1024: continue
        text=archive.extractfile(member).read().decode(errors='replace')
        for phy,raw in re.findall(r'phyId\[([01])\] local_ip\[0x([0-9a-fA-F]+)\]',text):
            addresses[int(phy)]=str(ipaddress.IPv4Address(struct.pack('<I',int(raw,16))))
tool=shutil.which('hccn_tool')
if not tool:
    tool=next((str(path) for path in (Path('/usr/local/Ascend/driver/tools/hccn_tool'),Path('/usr/local/Ascend/driver/bin/hccn_tool')) if path.is_file()),None)
queries=[]
get_help=[]
if tool:
    p=command([tool,'-h','-g'])
    help_lines=(p.stdout+p.stderr).decode(errors='replace').splitlines()
    indices=set(range(min(10,len(help_lines))))
    for i,line in enumerate(help_lines):
        if re.search(r'(?i)(\-ip\b|npu_info|\-i\b|\-u\b|\-p\b|example|default)',line):
            indices.update(range(max(0,i-1),min(len(help_lines),i+4)))
    get_help=[clean(help_lines[i]) for i in sorted(indices)[:72]]
    for device in (0,1):
        p=command([tool,'-g','-ip','-i',str(device)])
        lines=(p.stdout+p.stderr).decode(errors='replace').splitlines()
        queries.append(dict(device=device,exit_code=p.returncode,output=[clean(line) for line in lines[:8]]))
        if p.returncode==0:
            ips=[ip for ip in re.findall(r'\b(?:\d{1,3}\.){3}\d{1,3}\b','\n'.join(lines)) if not ip.startswith('255.') and ip!='0.0.0.0']
            if device not in addresses and len(set(ips))==1: addresses[device]=ips[0]
mapping=[]
inspected=0
for node in sorted(Path('/sys/class/infiniband_verbs').glob('uverbs*'))[:16]:
    ibdev=(node/'ibdev').read_text().strip()
    for port in sorted((Path('/sys/class/infiniband')/ibdev/'ports').glob('*'))[:4]:
        matches=[]
        for path in sorted((port/'gids').glob('*'))[:128]:
            inspected+=1
            try:
                address=ipaddress.IPv6Address(path.read_text().strip()).ipv4_mapped
            except ValueError:
                continue
            if address is None or str(address) not in addresses.values(): continue
            matches.append(dict(gid_index=path.name,ip=str(address),devices=[d for d,ip in addresses.items() if ip==str(address)]))
        if matches: mapping.append(dict(uverbs=node.name,ibdev=ibdev,port=port.name,matches=matches))
inventory=dict(version=1,defaults=dict(devices=[0,1],probe_timeout_seconds=15),environments=[dict(name='rdma-mapping-local',ssh='local')])
checker=root/'.arcvexa/packages/docker'/runtime[:12]/'unpacked/check_npu_status.py'
p=subprocess.run(['/usr/bin/python3.11',str(checker),'-'],input=json.dumps(inventory).encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
assert p.returncode in (0,1,3)
occupancy=json.loads(p.stdout)
observed=[dict(id=item['id'],state=item['state']) for item in occupancy['environments'][0]['devices']]
print(json.dumps(dict(read_only=True,container_started=False,npu_tests_run=False,container_state='exited',container_pid=0,
    selected_device_ips=addresses,hccn_tool_found=tool is not None,hccn_get_help=get_help,hccn_queries=queries,matched_rdma_endpoints=mapping,
    gid_entries_inspected=inspected,current_occupancy=observed,safe_to_use=occupancy['safe_to_use']),ensure_ascii=True))
'''


if __name__ == '__main__':
    inspector.main(prefix='green-docker-rdma-mapping-v2')
