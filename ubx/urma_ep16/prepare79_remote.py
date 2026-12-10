"""Build a host-derived task-local CLOS route map and locate existing HCCL evidence on server79."""
import concurrent.futures,json,os,pathlib,re,shutil,subprocess


def objects(node,key):
    if isinstance(node,dict):
        if key in node:yield node
        for child in node.values():yield from objects(child,key)
    elif isinstance(node,list):
        for child in node:yield from objects(child,key)


def clean(node):
    if isinstance(node,list):
        node[:]=[v for v in node if not(isinstance(v,dict) and isinstance(v.get('addr'),str) and len(v['addr'])==12)]
        for child in node:clean(child)
    elif isinstance(node,dict):
        for child in node.values():clean(child)


folder=pathlib.Path('/root/ubx-ep16-urma-79-topology');folder.mkdir(exist_ok=True)
sources=[pathlib.Path(p) for p in ('/etc/hccl_rootinfo.json','/etc/hccl_rootinfo.json.bak')]
source=next((p for p in sources if p.is_file()),None)
if source is None:
    source=folder/'hccl_rootinfo.json'
    if not source.is_file():
        with (folder/'rootinfo-generator.log').open('wb') as log:
            result=subprocess.run(['mindcluster-tools','rootinfo','--output',str(source)],stdout=log,stderr=subprocess.STDOUT,timeout=90)
        assert result.returncode==0,'RootInfo generation failed; inspect task-local generator log'
data=json.loads(source.read_bytes());clean(data);devices=list(objects(data,'device_id'));assert len(devices)==16
for device in devices:
    entries=list(objects(device,'addr'));assert entries and all(re.fullmatch('[a-fA-F0-9]{32}',entry['addr']) for entry in entries)
    aggregate=[entry for entry in entries if len(entry['ports'])==4];assert len(aggregate)==1
    ports=set(aggregate[0]['ports'])
    for entry in entries:
        if len(entry['ports'])==1 and entry['ports'][0] in ports:entry['ports']=[]
    owned=[p for entry in entries for p in entry['ports']];assert len(owned)==len(set(owned))
target=folder/'same_zone_across_4p-rootinfo.json'
if target.exists():assert json.loads(target.read_bytes())==data
else:target.write_text(json.dumps(data))
nics=[dict(name=p.name,path=str((p/'device').resolve())) for p in sorted(pathlib.Path('/sys/class/infiniband').glob('*'))]

def mapping(device):
    result=subprocess.run(['npu-smi','info','-t','board','-i',str(device)],capture_output=True,text=True,timeout=15)
    assert result.returncode==0,'NPU board metadata query failed'
    match=re.search(r'PCIe Bus Info\s*:\s*([0-9a-fA-F:.]+)',result.stdout);assert match,'NPU PCIe location missing'
    pci=match.group(1).lower();path=str((pathlib.Path('/sys/bus/pci/devices')/pci).resolve())
    scores=[(len(pathlib.Path(os.path.commonpath([path,nic['path']])).parts),nic['name']) for nic in nics]
    maximum=max(score for score,_ in scores)
    return dict(device=device,pci=pci,nearest_nics=[name for score,name in scores if score==maximum])
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:device_map=list(pool.map(mapping,range(16)))
records=[];visited=0
skip={'.git','.cache','.local','source','src','include','3rdparty','third_party','node_modules','site-packages','CMakeFiles','runtime-build','runtime-install','fixtures','testcase','TileXR'}
roots=[p for base in ('/root','/tmp') for p in pathlib.Path(base).glob('*') if p.is_dir() and any(s in p.name.lower() for s in ('ubx','hccl','qualif','forward'))]
for root in sorted(roots):
    for directory,children,files in os.walk(root):
        depth=len(pathlib.Path(directory).relative_to(root).parts)
        children[:]=[name for name in children if name not in skip] if depth<3 else []
        for name in files:
            visited+=1
            if visited>60000:break
            path=pathlib.Path(directory)/name
            if not name.endswith(('.json','.log','.txt')) or name=='CMakeCache.txt':continue
            if not any(s in str(path).lower() for s in ('hccl','qualif')):continue
            if len(records)>=24:continue
            try:
                size=path.stat().st_size;row=dict(path=str(path),bytes=size)
                if size<65536:
                    text=path.read_text(errors='replace')
                    if path.suffix=='.json':
                        try:
                            value=json.loads(text)
                            if isinstance(value,dict):row['keys']=list(value)[:16]
                        except ValueError:row['invalid_json']=True
                    row['evidence']=[line.strip()[:160] for line in text.splitlines() if re.search(r'passed|correctness|aiv_only|rank.size|all_reduce_test|alltoall_test',line,re.I)][-3:]
                records.append(row)
            except OSError:pass
        if visited>60000:break
    if visited>60000:break
(folder/'retained-evidence-index.json').write_text(json.dumps(dict(records=records,visited=visited)))
print(json.dumps(dict(hostname=subprocess.check_output(['hostname'],text=True).strip(),rootinfo=str(target),source=str(source),devices=len(devices),device_map=device_map,
    record_candidates=records[:12],candidate_count=len(records),search_truncated=visited>60000,
    tools={name:shutil.which(name) for name in ('mindcluster-tools','mpirun','mpiexec')},
    installed_hccl=[str(p) for p in pathlib.Path('/usr/local/Ascend/cann-9.2.T101/tools/hccl_test').glob('bin/*')][:8]),separators=(',',':')))
