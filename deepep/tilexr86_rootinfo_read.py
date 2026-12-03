"""Read .86 RootInfo/topology and reproduce the current explicit route selection."""
import json
from pathlib import Path
import subprocess

REMOTE = r'''
import hashlib,json,os,pathlib,subprocess
def emit(value):print(json.dumps(value),flush=True)
def objects(value,key):
    if isinstance(value,dict):
        if key in value:yield value
        for child in value.values():yield from objects(child,key)
    elif isinstance(value,list):
        for child in value:yield from objects(child,key)
def load(path):
    p=pathlib.Path(path)
    assert p.stat().st_size <= 16*1024*1024,'metadata file exceeds inspection bound'
    raw=p.read_bytes()
    return json.loads(raw),hashlib.sha256(raw).hexdigest()
root_path=os.environ.get('TILEXR_INSPECT_ROOTINFO_PATH') or os.environ.get('TILEXR_UDMA_ROOTINFO_PATH') or '/etc/hccl_rootinfo.json'
emit({'host':'90.90.93.86','read_only':True,'rootinfo_path':root_path,'rootinfo_exists':pathlib.Path(root_path).is_file(),'scope':'Host metadata only; no ACL initialization or kernel launch'})
if not pathlib.Path(root_path).is_file():
    import time
    roots=['/etc','/usr/local/Ascend/driver','/usr/local/Ascend/cann-9.3.0','/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69','/root']
    candidates=[];visited=0;deadline=time.monotonic()+35
    skip={'.git','__pycache__','node_modules','miniconda3','.cache','cache','tmp','opp','build','dispatch-build','runtime-build','site-packages','.venv','.venv-repeat19','include','lib64'}
    for base in roots:
        max_depth=2 if base=='/root' else 8
        for directory,dirs,files in os.walk(base):
            visited+=1
            dirs[:]=[d for d in dirs if d not in skip and not d.startswith('jit-cache')]
            if len(pathlib.Path(directory).relative_to(base).parts)>=max_depth:dirs[:]=[]
            for name in files:
                low=name.lower()
                if ('rootinfo' in low or 'root_info' in low or ('topo' in low and low.endswith(('.json','.xml')))):
                    p=pathlib.Path(directory)/name
                    candidates.append({'path':str(p),'bytes':p.stat().st_size})
            if visited>=15000 or time.monotonic()>=deadline:break
        if visited>=15000 or time.monotonic()>=deadline:break
    emit({'default_rootinfo_missing':True,'visited_directories':visited,'candidate_files':candidates[:70],'candidate_count':len(candidates),'bounded_search':True})
    raise SystemExit(0)
root,root_sha=load(root_path)
paths=[v['topo_file_path'] for v in objects(root,'topo_file_path')]
topo_path=pathlib.Path(paths[0]) if paths and isinstance(paths[0],str) else None
topo_exists=topo_path is not None and topo_path.is_file()
emit({'rootinfo_sha256':root_sha,'topology_path':str(topo_path) if topo_path else None,'topology_exists':topo_exists,'root_keys':list(root)[:16] if isinstance(root,dict) else []})
topo,topo_sha=load(topo_path) if topo_exists else ({},None)
devices={}
for value in objects(root,'device_id'):
    if 'local_id' not in value:continue
    did,lid=int(value['device_id']),int(value['local_id'])
    entries=[]
    for index,eid in enumerate(objects(value,'addr')):
        ports=eid.get('ports')
        assert isinstance(ports,list) and len(ports)<=32
        entries.append({'eid_index':index,'ports':ports,'port_count':len(ports)})
    assert did not in devices and len(entries)<=32
    devices[did]={'device_id':did,'local_id':lid,'eid_count':len(entries),'eids':entries}
assert devices and len(devices)<=64
offset=min(devices)
edges=[e for e in objects(topo,'local_a') if 'local_b' in e or 'local_b_ports' in e]
all_a=list(objects(topo,'local_a'))
emit({'topology_sha256':topo_sha,'device_id_offset':offset,'rootinfo_device_count':len(devices),'topology_pair_edges':len(edges),'other_local_a_records':len(all_a)-len(edges)})
mapping={}
for logical in range(16):
    value=devices.get(logical+offset,devices.get(logical))
    if value:
        mapping[logical]=value
        emit({'logical_device_argument':logical,**value})
for name,group in [('within_4p',[0,1,2,3]),('same_zone_across_4p',[0,4,8,12])]:
    routes=[]
    for source in group:
        for target in group:
            if source==target:continue
            item={'source_device':source,'target_device':target,'resolved':False}
            if source not in mapping or target not in mapping:
                item['reason']='device mapping absent';routes.append(item);continue
            a,b=mapping[source]['local_id'],mapping[target]['local_id']
            port=None
            for edge in edges:
                if edge.get('local_a')==a and edge.get('local_b')==b:
                    ports=edge.get('local_a_ports',[]);port=ports[0] if ports else None;break
                if edge.get('local_b')==a and edge.get('local_a')==b:
                    ports=edge.get('local_b_ports',[]);port=ports[0] if ports else None;break
            item.update(source_local_id=a,target_local_id=b,selected_port=port)
            matches=[e for e in mapping[source]['eids'] if port in e['ports']]
            if port is not None and len(matches)==1:item.update(resolved=True,eid_index=matches[0]['eid_index'],eid_ports=matches[0]['ports'])
            else:item['reason']='no matching NPU-pair edge or unambiguous EID'
            routes.append(item)
    counts={str(source):len({r['eid_index'] for r in routes if r['source_device']==source and r['resolved']}) for source in group}
    emit({'experiment':name,'routes':routes,'selected_distinct_eids_per_device':counts,'all_pair_routes_resolved':all(r['resolved'] for r in routes),'port_count_override_ignored_for_same_node_nonshared':True})
result=subprocess.run(['npu-smi','info','-m'],capture_output=True,text=True,timeout=20)
emit({'npu_mapping_query_exit':result.returncode,'npu_mapping':result.stdout[:6000],'stderr':result.stderr[:300]})
'''


def main():
    artifact = Path(r'D:\7_server_check\crose-zone\TileXR-UBX-d54f5ef206e8')
    inventory = Path.cwd() / 'tilexr86-rootinfo-clusters.json'
    inventory.write_text(json.dumps({'version': 1, 'clusters': {'rootinfo86': {
        'user': 'root', 'hosts': [{'name': 'node86', 'address': '90.90.93.86'}]}}}))
    # Send non-trivial remote logic through tssh stdin; no remote file writes.
    wrapper = 'import os,json\npayload=' + repr(REMOTE) + '\nfor path in ("/etc/hccl_rootInfo.json","/etc/new_hccl_rootinfo.json"):\n    os.environ["TILEXR_INSPECT_ROOTINFO_PATH"]=path\n    try: exec(compile(payload,"rootinfo-inspect","exec"),{})\n    except Exception as error: print(json.dumps({"rootinfo_path":path,"inspection_error":str(error)}),flush=True)\n'
    script = "set -eu\n/usr/bin/python3 - <<'PY_ROOTINFO'\n" + wrapper + "\nPY_ROOTINFO\n"
    command = ['cmd.exe', '/d', '/c', str(artifact / 'tssh/tssh.cmd'),
               '-C', 'rootinfo86', '-c', str(inventory), '-I', '--timeout', '60', '--', 'bash', '-s']
    result = subprocess.run(command, input=script.encode(), capture_output=True, timeout=90)
    Path('rootinfo86.stdout').write_bytes(result.stdout)
    Path('rootinfo86.stderr').write_bytes(result.stderr)
    assert result.returncode == 0, 'read-only inspection failed; inspect saved rootinfo86 logs'
    output = result.stdout.decode('utf-8')
    assert len(result.stdout) < 50000
    for line in output.splitlines():
        try:
            value = json.loads(line)
        except ValueError:
            value = {'transport_line': line}
        print(json.dumps(value), flush=True)


if __name__ == '__main__':
    main()
