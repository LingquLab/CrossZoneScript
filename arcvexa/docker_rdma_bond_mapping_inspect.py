"""从GID属性取得真实接口名，只对选定卡GET查询IP，补齐RDMA映射；不修改网络。"""
import docker_hccp_metadata_inspect as inspector

inspector.REMOTE = r'''
import io,ipaddress,json,re,subprocess,tarfile
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
runtime='8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa'
receipt=json.loads((root/'.arcvexa/docker-validation'/runtime/'rdma-hrn5-probe.json').read_text())
assert receipt['owned_container_stopped'] and receipt['failed_stage']=='mc2_ep2_smoke'
tool='/usr/local/Ascend/driver/tools/hccn_tool'
def command(argv,timeout=30):
    return subprocess.run(argv,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout)
def clean(line):
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f]','',line)[:350]
p=command(['docker','container','inspect',receipt['container']])
assert p.returncode==0
container=json.loads(p.stdout)[0]
assert container['State']['Status']=='exited' and container['State']['Pid']==0
p=command([tool,'-h','-ip'])
help_text=(p.stdout+p.stderr).decode(errors='replace')
assert len(help_text)<=65536 and '-d' in help_text
endpoints=[]
for node in sorted(Path('/sys/class/infiniband_verbs').glob('uverbs*'))[:16]:
    ibdev=(node/'ibdev').read_text().strip()
    for port in sorted((Path('/sys/class/infiniband')/ibdev/'ports').glob('*'))[:4]:
        for gid in sorted((port/'gids').glob('*'))[:128]:
            try: address=ipaddress.IPv6Address(gid.read_text().strip()).ipv4_mapped
            except ValueError: continue
            if address is None or address.is_unspecified: continue
            path=port/'gid_attrs/ndevs'/gid.name
            ndev=path.read_text().strip() if path.is_file() else ''
            endpoints.append(dict(uverbs=node.name,ibdev=ibdev,port=port.name,gid_index=gid.name,ip=str(address),netdev=ndev))
netdevs=sorted({item['netdev'] for item in endpoints if re.fullmatch(r'[a-zA-Z0-9_.:-]{1,32}',item['netdev'])})
assert 0<len(netdevs)<=16
queries=[]
device_ips={}
for device in (0,1):
    found=set()
    for netdev in netdevs:
        p=command([tool,'-g','-ip','-i',str(device),'-d',netdev],timeout=10)
        text=(p.stdout+p.stderr).decode(errors='replace')
        queries.append(dict(device=device,netdev=netdev,exit_code=p.returncode,output=[clean(line) for line in text.splitlines()[:4]]))
        if p.returncode==0:
            ips=set(re.findall(r'\b(?:\d{1,3}\.){3}\d{1,3}\b',text))
            found.update(ip for ip in ips if any(item['ip']==ip and item['netdev']==netdev for item in endpoints))
    if len(found)==1: device_ips[device]=next(iter(found))
mapping=[dict(item,devices=[device for device,ip in device_ips.items() if ip==item['ip']]) for item in endpoints if item['ip'] in device_ips.values()]
inventory=dict(version=1,defaults=dict(devices=[0,1],probe_timeout_seconds=15),environments=[dict(name='bond-mapping-local',ssh='local')])
checker=root/'.arcvexa/packages/docker'/runtime[:12]/'unpacked/check_npu_status.py'
p=subprocess.run(['/usr/bin/python3.11',str(checker),'-'],input=json.dumps(inventory).encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
assert p.returncode in (0,1,3)
occupancy=json.loads(p.stdout)
print(json.dumps(dict(read_only=True,container_started=False,npu_tests_run=False,container_state='exited',container_pid=0,
    hccn_ip_help=[clean(line) for line in help_text.splitlines()[:40]],netdev_candidates=netdevs,hccn_queries=queries,
    selected_device_ips=device_ips,matched_rdma_endpoints=mapping,mapping_complete=set(device_ips)=={0,1},
    current_occupancy=[dict(id=item['id'],state=item['state']) for item in occupancy['environments'][0]['devices']],
    safe_to_use=occupancy['safe_to_use']),ensure_ascii=True))
'''


if __name__ == '__main__':
    inspector.main(prefix='green-docker-rdma-bond-mapping')
