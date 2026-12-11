"""Warm only the 24 directed NIC paths used by EP16, without changing neighbor or NIC settings."""
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time


def warm_ep16_paths(case,nics):
    started=time.monotonic();ip=shutil.which('ip');ping=shutil.which('ping')
    assert ip and ping,'iproute2 and ping are required for the path control'
    assert len(nics)==16 and all(nics[index]==nics[index^1] for index in range(16))
    for rank,nic in enumerate(nics):
        text=(case/f'rank{rank}/worker.log').read_text(errors='replace')
        selected=re.findall(r'RDMA selected (\S+) port=(\d+) gid_index=(\d+)',text)
        assert selected and all(row==(nic,'1','0') for row in selected),'path warmup requires the actual QPs to use port 1 and GID 0'
    names=[nics[2*index] for index in range(8)]
    assert len(set(names))==8
    devices=[];gids=[]
    for name in names:
        nic=Path('/sys/class/infiniband')/name
        gid=ipaddress.IPv6Address((nic/'ports/1/gids/0').read_text().strip())
        assert gid.is_link_local and gid.ipv4_mapped is None
        netdevs=sorted(path.name for path in (nic/'device/net').glob('*'))
        assert len(netdevs)==1
        devices.append(netdevs[0]);gids.append(str(gid))
    def read_neighbors():
        rows=[]
        for source,dev in enumerate(devices):
            completed=subprocess.run([ip,'-j','neigh','show','dev',dev],capture_output=True,text=True,timeout=5)
            assert completed.returncode==0
            entries=json.loads(completed.stdout)
            peers=sorted({((source*2)^offset)//2 for offset in (6,7,10,11,14,15)})
            for destination in peers:
                states=[entry.get('state',[]) for entry in entries
                        if str(ipaddress.ip_address(entry['dst']))==gids[destination]]
                rows.append({'source_nic_index':source,'destination_nic_index':destination,'states':states})
        return rows
    result={'enabled':True,'phase':'after all ranks initialized; before choosing first common clock target',
            'before':read_neighbors(),'paths':[],'probe_requests_per_path':2,
            'scope':'ICMP probes warm neighbor and forwarding paths together; they do not isolate either mechanism'}
    def probe_source(source):
        rows=[];dev=devices[source]
        peers=sorted({((source*2)^offset)//2 for offset in (6,7,10,11,14,15)})
        for destination in peers:
            route=subprocess.run([ip,'-j','-6','route','get',gids[destination],'oif',dev],
                                 capture_output=True,text=True,timeout=5)
            row={'source_nic_index':source,'destination_nic_index':destination,
                 'route_exit_code':route.returncode}
            if route.returncode!=0:
                row['error']='route query failed';rows.append(row);continue
            entries=json.loads(route.stdout)
            if len(entries)!=1 or entries[0].get('dev')!=dev or entries[0].get('type')=='local':
                row['error']='route does not establish transmission through the selected NIC';rows.append(row);continue
            row['route_dev']=entries[0]['dev'];row['route_type']=entries[0].get('type','unicast')
            environment=os.environ.copy();environment['LC_ALL']='C'
            completed=subprocess.run([ping,'-6','-n','-I',dev,'-c','2','-i','0.2','-W','1','-w','3','-s','8',
                                      gids[destination]],capture_output=True,text=True,timeout=5,env=environment)
            stats=re.search(r'(\d+) packets transmitted,\s*(\d+) (?:packets )?received',completed.stdout)
            row.update(exit_code=completed.returncode,
                       transmitted=int(stats[1]) if stats else None,received=int(stats[2]) if stats else None)
            rows.append(row)
        return rows
    with ThreadPoolExecutor(max_workers=8) as pool:
        for rows in pool.map(probe_source,range(8)):result['paths'].extend(rows)
    result['after']=read_neighbors();result['elapsed_ms']=round((time.monotonic()-started)*1000,3)
    result['successful_paths']=sum(row.get('exit_code')==0 and row.get('transmitted')==2 and row.get('received')==2
                                   for row in result['paths'])
    (case/'path-warmup.json').write_text(json.dumps(result))
    assert len(result['paths'])==24 and result['successful_paths']==24,'NIC path warmup incomplete; BS512 dispatch was not released'
    assert 0<result['elapsed_ms']<30000,'warmup exceeded the bounded Host delay control'
    return result
