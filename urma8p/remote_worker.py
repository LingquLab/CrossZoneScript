# Copyright (c) 2026 TileXR Project.
# 在独立任务目录构建候选、核对环境并执行显式请求的资格测试；不修改系统安装。
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tarfile

args = json.loads(sys.argv[1])
root = Path(args['root'])
revision = args['revision']
assert root.name == 'urma8p-' + revision[:12] and root.parent.name == 'clock'

approved_jobs={
    '5a55207d-e8dd-4581-b653-43a93bb43019':('hyperinstance-p68sn-00008','dac49f53-2113-4b84-ab02-406174732619'),
    '738a007a-b3ad-4b23-99a3-18e2ae06ef1f':('hyperinstance-nt6kz-00001','e4a53840-118f-4914-9d19-7475ec500a23'),
    'b842e680-85cf-4dcd-84e1-1d6e514f605f':('hyperinstance-74whb-00003','3ebfaddc-a148-426e-8783-08d4637690de'),
    '447a1b93-5793-4e51-9ee3-e2ed3d0a3af5':('hyperinstance-q5fbm-00004','bc07163e-8f78-4e9f-98cc-e064de5c2183')}
if args.get('job_id'):
    import platform
    assert args['job_id'] in approved_jobs
    expected_host,expected_boot=approved_jobs[args['job_id']]
    assert platform.node()==expected_host
    assert Path('/proc/sys/kernel/random/boot_id').read_text().strip()==expected_boot

def emit(**fields):
    print(json.dumps(dict(task='urma8p', revision=revision, **fields), ensure_ascii=False), flush=True)

def execute(script, label, timeout):
    log = root / (label + '.log')
    with log.open('w') as stream:
        process = subprocess.Popen(['bash', '-s'], stdin=subprocess.PIPE, stdout=stream,
                                   stderr=subprocess.STDOUT, text=True, start_new_session=True)
        try:
            process.communicate(script, timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=10)
            emit(stage=label, status='TIMEOUT', log=str(log))
            raise SystemExit(1)
    if process.returncode:
        lines = log.read_text(errors='replace').splitlines()
        errors = [line[:500] for line in lines if any(t in line.lower() for t in
                  ('error:', 'fatal error', 'cmake error', 'undefined reference', 'not found', 'failed'))]
        emit(stage=label, status='FAIL', exit_code=process.returncode, errors=errors[-10:], log=str(log))
        raise SystemExit(1)
    emit(stage=label, status='PASS', log=str(log))

if args['action'] == 'inspect_clos_capabilities':
    document=json.loads(Path('/etc/hccl_rootinfo.json').read_text())
    observations=[]; groups=[]
    for rank in document.get('rank_list',[]):
        device=int(rank['device_id']); assert 0<=device<8
        for level in rank.get('level_list',[]):
            if level.get('net_layer')!=1 or level.get('net_type')!='CLOS': continue
            for address in level.get('rank_addr_list',[]):
                if address.get('addr_type')!='EID': continue
                ports=address.get('ports',[]); assert len(ports) in (2,6)
                role='clos'+str(len(ports))
                groups.append(dict(device=device,role=role,plane_id=address.get('plane_id'),ports=ports))
                for name in ports:
                    pair=name.split('/'); assert len(pair)==2 and all(part.isdigit() for part in pair)
                    udie,port=map(int,pair)
                    command=['hccn_tool','-g','-speed','-i',str(device),'-u',str(udie),'-p',str(port)]
                    result=subprocess.run(command,capture_output=True,text=True,timeout=8)
                    rows=[]
                    for line in result.stdout.splitlines():
                        columns=[part.strip() for part in line.split('|')[1:-1]]
                        if len(columns)==7 and all(part.isdigit() for part in columns[:3]):
                            rows.append(dict(speed=columns[3],cap=columns[4],width=columns[5],status=columns[6]))
                    observations.append(dict(device=device,role=role,udie=udie,port=port,query_exit=result.returncode,rows=rows))
    assert len(groups)==16 and len(observations)==64
    emit(stage='clos_capabilities',diagnostic_completed=True,groups=groups,observations=observations)
    raise SystemExit(0)

if args['action'] == 'inspect_port_classes':
    document=json.loads(Path('/etc/hccl_rootinfo.json').read_text())
    ranks=[]
    for rank in document.get('rank_list',[]):
        levels=[]; eid_index=0
        for level in rank.get('level_list',[]):
            eids=[]
            for address in level.get('rank_addr_list',[]):
                if address.get('addr_type')!='EID': continue
                ports=address.get('ports',[])
                eids.append(dict(eid_index=eid_index,port_count=len(ports),ports=ports,plane_id=address.get('plane_id')))
                eid_index+=1
            levels.append(dict(net_layer=level.get('net_layer'),net_type=level.get('net_type'),
                               eids=eids))
        ranks.append(dict(device_id=rank.get('device_id'),local_id=rank.get('local_id'),levels=levels))
    topo=json.loads(Path(document['topo_file_path']).read_text()); edges=[]
    device_to_local={int(rank['device_id']):int(rank['local_id']) for rank in document.get('rank_list',[])}
    local_to_device={local:device for device,local in device_to_local.items()}
    current_local=device_to_local[0]
    def visit(value):
        if isinstance(value,dict):
            if 'local_a' in value and 'local_b' in value and (int(value['local_a'])==current_local or int(value['local_b'])==current_local):
                edge={key:value.get(key) for key in ('local_a','local_b','local_a_ports','local_b_ports',
                    'net_layer','topo_type','link_type','protocols')}
                edge['device_a']=local_to_device.get(int(value['local_a']))
                edge['device_b']=local_to_device.get(int(value['local_b']))
                edges.append(edge)
            for child in value.values(): visit(child)
        elif isinstance(value,list):
            for child in value: visit(child)
    visit(topo)
    emit(stage='port_classes',diagnostic_completed=True,ranks=ranks,device0_local_id=current_local,device0_edges=edges[:32])
    raise SystemExit(0)

if args['action'] == 'inspect_device_availability':
    import re
    result=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
    assert result.returncode==0,'Device availability query failed'
    devices=[line.strip()[:300] for line in result.stdout.splitlines() if 'Ascend950' in line]
    processes=[]
    for line in result.stdout.splitlines():
        columns=[part.strip() for part in line.split('|')[1:-1]]
        if len(columns)<4 or not columns[0].isdigit() or not columns[1].isdigit(): continue
        driver_pid=int(columns[1]); container_pid=int(columns[-1]) if columns[-1].isdigit() else driver_pid
        owned=False
        try:
            output=(Path('/proc')/str(container_pid)/'fd/1').resolve()
            owned=output.name.startswith('rank') and output.suffix=='.log' and str(output).startswith(str(root.parent)+'/urma8p-')
        except OSError: pass
        processes.append(dict(device=int(columns[0]),driver_pid=driver_pid,container_pid=container_pid,owned_test_log=owned))
    emit(stage='device_availability',diagnostic_completed=True,device_rows=devices,
         idle_device_count=result.stdout.count('No running processes found in NPU'),processes=processes)
    raise SystemExit(0)

if args['action'] == 'inspect_fullmesh_counter_format':
    observations=[]
    for query in ('port_info','bandwidth'):
        command=['hccn_tool','-g','-'+query,'-i','0','-u','0','-p','0']
        if query=='bandwidth': command+=['-time','100']
        result=subprocess.run(command,capture_output=True,text=True,timeout=15)
        lines=[line.strip()[:240] for line in (result.stdout+'\n'+result.stderr).splitlines()
               if line.strip() and not any(word in line.lower() for word in ('addr','eid','mac','serial','guid','uuid'))]
        observations.append(dict(query=query,device=0,udie=0,port=0,query_exit=result.returncode,output=lines[:35]))
    emit(stage='fullmesh_counter_format',diagnostic_completed=True,observations=observations)
    raise SystemExit(0)

if args['action'] == 'inspect_fullmesh_port_speeds':
    document=json.loads(Path('/etc/hccl_rootinfo.json').read_text())
    topo=json.loads(Path(document['topo_file_path']).read_text())
    ports={i:set() for i in range(8)}
    def collect(value):
        if isinstance(value,dict):
            if 'local_a' in value and 'local_b' in value:
                a=int(value['local_a']); b=int(value['local_b'])
                if a in ports and b in ports and a!=b:
                    ports[a].update(value.get('local_a_ports',[]))
                    ports[b].update(value.get('local_b_ports',[]))
            for child in value.values(): collect(child)
        elif isinstance(value,list):
            for child in value: collect(child)
    collect(topo)
    assert all(len(names)==7 for names in ports.values())
    observations=[]
    for device,names in ports.items():
        for name in sorted(names):
            pair=name.split('/')
            assert len(pair)==2 and all(x.isdigit() for x in pair)
            udie,port=map(int,pair)
            command=['hccn_tool','-g','-speed','-i',str(device),'-u',str(udie),'-p',str(port)]
            result=subprocess.run(command,capture_output=True,text=True,timeout=8)
            lines=[line.strip()[:180] for line in (result.stdout+'\n'+result.stderr).splitlines()
                   if line.strip() and not any(word in line.lower() for word in ('addr','eid','mac','serial','guid'))]
            observations.append(dict(device=device,udie=udie,port=port,query_exit=result.returncode,output=lines[:5]))
    emit(stage='fullmesh_port_speeds',diagnostic_completed=True,observations=observations)
    raise SystemExit(0)

if args['action'] == 'inspect_fullmesh_port_mapping':
    document=json.loads(Path('/etc/hccl_rootinfo.json').read_text())
    topo=json.loads(Path(document['topo_file_path']).read_text())
    ports={i:set() for i in range(8)}
    def collect(value):
        if isinstance(value,dict):
            if 'local_a' in value and 'local_b' in value:
                a=int(value['local_a']); b=int(value['local_b'])
                if a in ports and b in ports and a!=b:
                    ports[a].update(value.get('local_a_ports',[]))
                    ports[b].update(value.get('local_b_ports',[]))
            for child in value.values(): collect(child)
        elif isinstance(value,list):
            for child in value: collect(child)
    collect(topo)
    emit(stage='fullmesh_port_mapping',diagnostic_completed=True,
         devices=[dict(local_id=i,topology_ports=sorted(names)) for i,names in ports.items()])
    result=subprocess.run(['hccn_tool','-g','-dev_info','-i','0'],capture_output=True,text=True,timeout=15)
    lines=[line.strip()[:300] for line in (result.stdout+'\n'+result.stderr).splitlines()
           if any(word in line.lower() for word in ('udie','port','device','name','fail','error'))
           and not any(word in line.lower() for word in ('eid','addr','serial','mac','guid','uuid'))]
    emit(stage='port_device_metadata',diagnostic_completed=True,query_exit=result.returncode,
         relevant_lines=lines[:50])
    raise SystemExit(0)

if args['action'] == 'inspect_hccn_get_help':
    result=subprocess.run(['hccn_tool','-h','-g'],capture_output=True,text=True,timeout=15)
    lines=(result.stdout+'\n'+result.stderr).splitlines()
    assert result.returncode==0 and len(lines)<=400
    emit(stage='hccn_get_help',diagnostic_completed=True,
         help_lines=[line[:300] for line in lines])
    raise SystemExit(0)

if args['action'] == 'inspect_link_query_help':
    import shutil
    hints=[]
    for name in ('npu-smi','hccn_tool'):
        path=shutil.which(name)
        if path is None:
            hints.append(dict(tool=name,available=False)); continue
        command=[path,'info','-h'] if name=='npu-smi' else [path,'-h']
        result=subprocess.run(command,capture_output=True,text=True,timeout=15)
        lines=(result.stdout+'\n'+result.stderr).splitlines()
        hints.append(dict(tool=name,available=True,help_exit=result.returncode,
                          help_lines=[line[:300] for line in lines[:100]]))
    emit(stage='link_query_help',diagnostic_completed=True,tools=hints)
    raise SystemExit(0)

if args['action'] == 'inspect_link_query_tools':
    import shutil
    hints=[]
    for name in ('npu-smi','uburma_admin'):
        path=shutil.which(name)
        if path is None:
            hints.append(dict(tool=name,available=False)); continue
        command=[path,'info','-h'] if name=='npu-smi' else [path,'-h']
        result=subprocess.run(command,capture_output=True,text=True,timeout=15)
        lines=[line.strip()[:300] for line in (result.stdout+'\n'+result.stderr).splitlines()
               if any(word in line.lower() for word in ('bandwidth','network','port','link','speed','type','show','stat','ub'))]
        hints.append(dict(tool=name,available=True,help_exit=result.returncode,query_help=lines[:30]))
    emit(stage='link_query_tools',diagnostic_completed=True,tools=hints)
    raise SystemExit(0)

if args['action'] == 'inspect_topology_limits':
    document=json.loads(Path('/etc/hccl_rootinfo.json').read_text())
    topology=Path(document['topo_file_path'])
    assert topology.is_absolute() and topology.is_file() and topology.stat().st_size<1048576
    topo=json.loads(topology.read_text())
    edge_shapes={}; neighbors={i:set() for i in range(8)}; port_counts={}; limits=[]
    def visit(value,path='$'):
        if isinstance(value,dict):
            if 'local_a' in value and 'local_b' in value:
                a=int(value['local_a']); b=int(value['local_b'])
                shape=json.dumps(sorted(value.keys()))
                edge_shapes[shape]=edge_shapes.get(shape,0)+1
                if a in neighbors and b in neighbors and a!=b:
                    neighbors[a].add(b); neighbors[b].add(a)
                    for key in ('local_a_ports','local_b_ports'):
                        n=len(value.get(key,[])); port_counts[n]=port_counts.get(n,0)+1
            for key,child in value.items():
                if any(word in key.lower() for word in ('bandwidth','speed','rate')) and isinstance(child,(int,float)) and len(limits)<32:
                    limits.append(dict(path=path+'.'+key,value=child))
                visit(child,path+'.'+key)
        elif isinstance(value,list):
            for i,child in enumerate(value): visit(child,path+'['+str(i)+']')
    visit(topo)
    emit(stage='topology_limits',diagnostic_completed=True,topology_path=str(topology),
         edge_shapes=[dict(keys=json.loads(key),count=count) for key,count in edge_shapes.items()],
         neighbor_counts=[dict(local_id=i,neighbors=len(peers)) for i,peers in neighbors.items()],
         endpoint_port_count_histogram=port_counts,numeric_bandwidth_fields=limits)
    raise SystemExit(0)

if args['action'] == 'inspect_rootinfo_address_types':
    import re
    path=Path(os.environ.get('TILEXR_UDMA_ROOTINFO_PATH','/etc/hccl_rootinfo.json'))
    document=json.loads(path.read_text()); counts={}
    def types(value):
        if isinstance(value,dict):
            if 'addr' in value:
                tag=value.get('addr_type'); address=value['addr']
                key=json.dumps(dict(addr_type=tag,tag_type=type(tag).__name__,
                    is_32hex=isinstance(address,str) and bool(re.fullmatch('[0-9a-fA-F]{32}',address))),sort_keys=True)
                counts[key]=counts.get(key,0)+1
            for child in value.values(): types(child)
        elif isinstance(value,list):
            for child in value: types(child)
    types(document)
    emit(stage='rootinfo_address_types',diagnostic_completed=True,
         counts=[dict(shape=json.loads(key),count=count) for key,count in counts.items()])
    raise SystemExit(0)

if args['action'] == 'inspect_rootinfo_schema':
    import re
    path=Path(os.environ.get('TILEXR_UDMA_ROOTINFO_PATH','/etc/hccl_rootinfo.json'))
    document=json.loads(path.read_text())
    shapes={}; examples=[]; devices=0
    def walk(value,location='$'):
        global devices
        if isinstance(value,dict):
            if 'device_id' in value: devices+=1
            if 'addr' in value:
                address=value['addr']; ports=value.get('ports')
                shape=dict(keys=sorted(value),address_type=type(address).__name__,
                           address_length=len(address) if isinstance(address,str) else None,
                           address_is_32hex=isinstance(address,str) and bool(re.fullmatch('[0-9a-fA-F]{32}',address)),
                           address_has_colon=isinstance(address,str) and ':' in address,
                           ports_type=type(ports).__name__,
                           port_element_types=sorted(set(type(p).__name__ for p in ports)) if isinstance(ports,list) else [])
                signature=json.dumps(shape,sort_keys=True)
                shapes[signature]=shapes.get(signature,0)+1
                if len(examples)<8: examples.append(dict(location=location,shape=shape))
            for key,child in value.items(): walk(child,location+'.'+key)
        elif isinstance(value,list):
            for index,child in enumerate(value): walk(child,location+'['+str(index)+']')
    walk(document)
    emit(stage='rootinfo_schema',diagnostic_completed=True,path=str(path),device_entries=devices,
         shape_counts=[dict(shape=json.loads(k),count=v) for k,v in shapes.items()],examples=examples)
    raise SystemExit(0)

if args['action'] == 'query_aiv_capacity':
    code = """import ctypes,json
from pathlib import Path
base=Path('/usr/local/Ascend/ascend-toolkit/latest/lib64')
library=base/'libascendcl.so'
assert library.is_file()
acl=ctypes.CDLL(str(library))
acl.aclInit.argtypes=[ctypes.c_char_p]; acl.aclInit.restype=ctypes.c_int
acl.aclrtGetDeviceInfo.argtypes=[ctypes.c_uint32,ctypes.c_int,ctypes.POINTER(ctypes.c_int64)]
acl.aclrtGetDeviceInfo.restype=ctypes.c_int
acl.aclFinalize.argtypes=[]; acl.aclFinalize.restype=ctypes.c_int
init=acl.aclInit(None)
assert init==0, 'aclInit failed: '+str(init)
rows=[]
for device in range(8):
 row={'device':device}
 for name,attr in [('vector',201),('cube',102),('aicore',101)]:
  value=ctypes.c_int64(-1); result=acl.aclrtGetDeviceInfo(device,attr,ctypes.byref(value))
  row[name]={'return_code':result,'count':value.value}
 rows.append(row)
finalize=acl.aclFinalize()
print(json.dumps({'devices':rows,'finalize_return':finalize}))
"""
    env=dict(os.environ)
    env['LD_LIBRARY_PATH']='/usr/local/Ascend/ascend-toolkit/latest/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:'+env.get('LD_LIBRARY_PATH','')
    result=subprocess.run([sys.executable,'-c',code],env=env,capture_output=True,text=True,timeout=25)
    values=[]
    for line in result.stdout.splitlines():
        try: value=json.loads(line)
        except ValueError: continue
        if isinstance(value,dict) and 'devices' in value: values.append(value)
    emit(stage='aiv_capacity',diagnostic_completed=result.returncode==0,exit_code=result.returncode,observations=values,error_excerpt=result.stderr[-700:] if result.returncode else '')
    assert result.returncode==0 and len(values)==1
    raise SystemExit(0)

if args['action'] == 'inspect_aiv_capacity_api':
    base=Path('/usr/local/Ascend/ascend-toolkit/latest/include/acl')
    matches=[]
    for path in sorted(base.glob('*.h'))[:80]:
        if path.stat().st_size>1024*1024: continue
        lines=path.read_text(errors='replace').splitlines()
        for index,line in enumerate(lines):
            if ('ACL_DEV_ATTR_' in line and any(word in line.upper() for word in ('CORE_NUM','CORE_COUNT','VECTOR','AIV'))) or 'aclrtGetDeviceInfo(' in line:
                matches.append(dict(file=path.name,line=index+1,text=' '.join(lines[max(0,index-1):index+3])[:700]))
    emit(stage='aiv_capacity_api',diagnostic_completed=True,matches=matches[:20])
    raise SystemExit(0)

if args['action'] == 'inspect_failed_case_logs':
    import re
    tag=args['run_tag']
    assert len(tag)<=40 and all(c.isalnum() or c=='-' for c in tag)
    directory=root/('smoke-134217728-'+tag)
    ledger=json.loads((directory/'processes.json').read_text())
    assert ledger['revision']==revision
    pids={str(pid) for pid in ledger['pids']}
    roots=[directory/'plog',Path('/root/ascend/log/debug/plog'),Path('/root/ascend/log/run/plog')]
    files=[]; visited=0
    for base in roots:
        if not base.is_dir(): continue
        for folder,dirs,names in os.walk(base):
            depth=len(Path(folder).relative_to(base).parts)
            if depth>=3: dirs[:]=[]
            for name in sorted(names):
                visited+=1
                if visited>20000: break
                if any(re.search(r'(?<![0-9])'+pid+r'(?![0-9])',name) for pid in pids):
                    path=Path(folder)/name
                    if path.is_file(): files.append(path)
            if visited>20000: break
    records=[]; budget=32*1024*1024
    for path in sorted(set(files),key=lambda p:(p.stat().st_mtime,str(p)))[:64]:
        size=path.stat().st_size; limit=min(size,2*1024*1024,budget)
        if limit<=0: break
        with path.open('rb') as stream: raw=stream.read(limit)
        budget-=len(raw)
        errors=[]
        for line in raw.decode(errors='replace').splitlines():
            if re.search(r'\b(ERROR|FATAL)\b|timeout|timed out|exception|failed',line,re.I):
                if any(word in line.lower() for word in ('password','secret','private key','access_key','token=')): continue
                errors.append(line[:650])
        records.append(dict(file=path.name,bytes=size,read_bytes=len(raw),matching_lines=len(errors),first_errors=errors[:3],last_error=errors[-1:] if len(errors)>3 else []))
    emit(stage='failed_case_first_logs',diagnostic_completed=True,run_tag=tag,pids=sorted(pids),matching_files=len(files),logs=records[:24],read_limit_bytes=32*1024*1024)
    raise SystemExit(0)

if args['action'] == 'inspect_interrupted_case':
    peer_bytes=int(args.get('peer_bytes',134217728)); tag=args['run_tag']
    assert 0<peer_bytes<=134217728 and len(tag)<=40 and all(c.isalnum() or c=='-' for c in tag)
    directory=root/('smoke-'+str(peer_bytes)+'-'+tag)
    summary=directory/'summary.json'; ledger_path=directory/'processes.json'
    ledger=json.loads(ledger_path.read_text()) if ledger_path.is_file() else {}
    if ledger: assert ledger['revision']==revision and str(ledger['binary']).startswith(str(root)+'/build/tests/collectives/')
    live=[]
    for rank,pid in enumerate(ledger.get('pids',[])):
        proc=Path('/proc')/str(pid); exists=proc.is_dir(); owned=False; state=None
        if exists:
            try:
                argv=(proc/'cmdline').read_bytes().split(b'\0')
                state=(proc/'stat').read_text().split(') ',1)[1].split()[0]
                owned=bool(argv) and argv[0].decode(errors='replace')==ledger['binary'] and (proc/'fd/1').resolve()==directory/('rank'+str(rank)+'.log')
            except (OSError,ValueError): pass
        live.append(dict(rank=rank,pid=pid,exists=exists,state=state,owned_test_process=owned))
    controllers=[]
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit(): continue
        try:
            raw=(proc/'cmdline').read_bytes()
            if str(root).encode() not in raw or tag.encode() not in raw: continue
            argv=raw.split(b'\0')
            if len(argv)<3 or argv[1]!=b'-' or 'python' not in Path(argv[0].decode()).name: continue
            request=json.loads(argv[2])
            if request.get('root')==str(root) and request.get('run_tag')==tag and request.get('action') in ('run_smoke','run_wire_sample'):
                controllers.append(int(proc.name))
        except (OSError,ValueError,UnicodeError): pass
    records=[]
    for rank in range(8):
        log=directory/('rank'+str(rank)+'.log'); parsed=[]; errors=[]
        if log.is_file():
            for line in log.read_text(errors='replace').splitlines():
                try: value=json.loads(line)
                except ValueError:
                    if any(word in line.lower() for word in ('error','fail','invalid')): errors.append(line[:400])
                    continue
                if isinstance(value,dict) and value.get('rank')==rank: parsed.append(value)
        records.append(dict(rank=rank,log_exists=log.is_file(),records=parsed,error_excerpt=errors[-3:]))
    saved=json.loads(summary.read_text()) if summary.is_file() else None
    if saved is not None: assert saved['revision']==revision
    device=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
    emit(stage='interrupted_case_state',diagnostic_completed=True,run_tag=tag,directory_exists=directory.is_dir(),
         summary_exists=summary.is_file(),saved_summary=saved,processes=live,controller_pids=controllers,rank_logs=records,
         device_query_exit=device.returncode,idle_device_count=device.stdout.count('No running processes found in NPU') if device.returncode==0 else None)
    raise SystemExit(0)

if args['action'] == 'inspect_smoke':
    peer_bytes=int(args.get('peer_bytes',512))
    tag=args.get('run_tag','')
    assert not tag or (len(tag)<=40 and all(c.isalnum() or c=='-' for c in tag))
    report=root/('smoke-'+str(peer_bytes)+('-'+tag if tag else ''))/'summary.json'
    if report.exists():
        value=json.loads(report.read_text())
        emit(stage='saved_candidate_smoke',diagnostic_completed=True,report_exists=True,
             peer_bytes=peer_bytes,outcome=value.get('outcome'),
             ranks=[dict(rank=r['rank'],exit_code=r['exit_code'],validated=r['validated']) for r in value.get('ranks',[])],
             errors=value.get('errors',[])[:8],sampled=value.get('sampled',False),
             wire_valid=value.get('wire_valid'),wire_rows=value.get('wire_rows',[]))
    else:
        emit(stage='saved_candidate_smoke',diagnostic_completed=True,report_exists=False)
    raise SystemExit(0)

if args['action']=='reuse_existing_build':
    assert args.get('job_id') in approved_jobs
    import platform
    assert platform.machine()=='aarch64' and Path('/usr/local/Ascend/ascend-toolkit/latest').resolve().name=='cann-9.2.2'
    manifest=json.loads((root/'build-manifest.json').read_text())
    assert manifest['revision']==revision and manifest['source_archive_sha256']==args['archive_sha256']
    assert hashlib.sha256((root/'candidate.tar.gz').read_bytes()).hexdigest()==args['archive_sha256']
    for item in manifest['artifacts']:
        assert hashlib.sha256(Path(item['path']).read_bytes()).hexdigest()==item['sha256']
    emit(stage='existing_build_reuse',status='PASS',original_build_job=manifest.get('job_id'),
         validation_job=args['job_id'],artifact_count=len(manifest['artifacts']),manifest=str(root/'build-manifest.json'))
    raise SystemExit(0)

if args['action']=='restore_test_executable_modes':
    import stat
    assert args.get('job_id') in approved_jobs
    manifest=json.loads((root/'build-manifest.json').read_text())
    assert manifest['revision']==revision
    paths={item['path']:item['sha256'] for item in manifest['artifacts']}
    changed=[]
    for name in ('test_urma_fullmesh8','test_urma_fullmesh_clos8','test_urma_alltoall8_control'):
        path=root/'build/tests/collectives'/name
        assert path.is_file() and not path.is_symlink() and str(path) in paths
        assert hashlib.sha256(path.read_bytes()).hexdigest()==paths[str(path)]
        before=stat.S_IMODE(path.stat().st_mode)
        if before & 0o111 == 0:
            path.chmod(before|stat.S_IXUSR)
        after=stat.S_IMODE(path.stat().st_mode)
        assert hashlib.sha256(path.read_bytes()).hexdigest()==paths[str(path)]
        changed.append(dict(binary=name,mode_before=oct(before),mode_after=oct(after),executable=os.access(path,os.X_OK),sha256=paths[str(path)]))
    emit(stage='test_executable_modes',diagnostic_completed=True,files=changed)
    assert all(row['executable'] for row in changed),'Execution still blocked; inspect mount/ACL without rerunning tests'
    raise SystemExit(0)

if args['action']=='inspect_current_validation':
    assert args.get('job_id')=='738a007a-b3ad-4b23-99a3-18e2ae06ef1f'
    directories=[root/'smoke-512-j738-pure-small-r2',root/'smoke-65540-j738-hybrid-small-r2',root/'smoke-65540-j738-control-small-r2',
                 root/'ports-fullmesh-j738-ports-fullmesh-r2',root/'ports-hybrid-j738-ports-hybrid-r2',
                 root/'ports-fullmesh-j738-extended-fullmesh',root/'ports-hybrid-j738-extended-hybrid']
    cases=[]
    for directory in directories:
        path=directory/'summary.json';saved=json.loads(path.read_text()) if path.is_file() else None
        ledger=directory/('launch.json' if directory.name.startswith('ports-') else 'processes.json')
        launch=json.loads(ledger.read_text()) if ledger.is_file() else {}
        alive=[]
        for rank,pid in enumerate(launch.get('pids',[])):
            proc=Path('/proc')/str(pid)
            if not proc.is_dir():continue
            owned=False
            try:
                argv=(proc/'cmdline').read_bytes().split(bytes([0]))
                owned=bool(argv) and argv[0].decode(errors='replace')==launch.get('binary') and (proc/'fd/1').resolve()==directory/('rank'+str(rank)+'.log')
            except OSError:pass
            alive.append(dict(rank=rank,pid=pid,owned=owned))
        row=dict(case=directory.name,directory_exists=directory.is_dir(),summary_exists=path.is_file(),live_processes=alive)
        if saved is not None:
            row['result']={k:saved.get(k) for k in ('status','outcome','error','execution_error','functional_check','occupancy_before','occupancy_after')}
            row['validated_ranks']=sum(bool(r.get('validated')) for r in saved.get('ranks',[]))
            row['sample_count']=len(saved.get('samples',[]));row['physical_ports']=len(saved.get('port_results',[]))
            row['errors']=saved.get('errors',[])[:8]
        cases.append(row)
    device=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
    current_processes=[]
    for line in device.stdout.splitlines():
        columns=[value.strip() for value in line.split('|')[1:-1]]
        if len(columns)<4 or not columns[0].isdigit() or not columns[1].isdigit():continue
        pid=int(columns[-1]) if columns[-1].isdigit() else int(columns[1])
        owned=False;binary=None;state=None
        try:
            proc=Path('/proc')/str(pid);argv=(proc/'cmdline').read_bytes().split(bytes([0]))
            binary=Path(argv[0].decode(errors='replace')).name if argv else None
            owned=bool(argv) and argv[0].decode(errors='replace').startswith(str(root)+'/build/tests/collectives/') and str((proc/'fd/1').resolve()).startswith(str(root)+'/')
            state=(proc/'stat').read_text().split(') ',1)[1].split()[0]
        except (OSError,ValueError):pass
        current_processes.append(dict(device=int(columns[0]),driver_pid=int(columns[1]),pid=pid,binary=binary,owned_task=owned,state=state))
    emit(stage='current_validation_state',diagnostic_completed=True,cases=cases,device_query_exit=device.returncode,current_processes=current_processes,
         idle_device_count=device.stdout.count('No running processes found in NPU') if device.returncode==0 else None)
    raise SystemExit(0)

if args['action']=='inspect_partial_port_measurements':
    import statistics
    directory=root/'ports-fullmesh-j738-ports-fullmesh-r2'
    original=json.loads((directory/'summary.json').read_text())
    valid=[row for row in original.get('samples',[]) if row.get('active_window')]
    grouped={}
    for row in valid: grouped.setdefault((row['device'],row['udie'],row['port']),[]).append(row)
    ports=[dict(device=k[0],udie=k[1],port=k[2],valid_samples=len(v),TX_min=min(x['TX'] for x in v),
          TX_mean=statistics.mean(x['TX'] for x in v),RX_min=min(x['RX'] for x in v),RX_mean=statistics.mean(x['RX'] for x in v)) for k,v in sorted(grouped.items())]
    ranks=[]
    for rank in range(8):
        rows=[];path=directory/('rank'+str(rank)+'.log')
        if path.is_file():
            for line in path.read_text(errors='replace').splitlines():
                try:value=json.loads(line)
                except ValueError:continue
                if isinstance(value,dict) and value.get('rank')==rank:rows.append(value)
        perf=[row for row in rows if 'mean_us' in row]
        correct=any(row.get('correctness')=='PASS' for row in rows)
        released=any(row.get('release')=='PASS' for row in rows)
        ranks.append(dict(rank=rank,correctness=correct,released=released,performance=perf,
             validated=correct and released and len(perf)==1 and perf[0].get('device_status')=='PASS' and perf[0].get('check')=='PASS'))
    emit(stage='partial_port_measurements',diagnostic_completed=True,original_status=original['status'],original_error=original.get('error'),
         original_report_unchanged=True,requested_samples_per_port=original.get('samples_requested'),
         valid_samples=len(valid),covered_endpoints=len(ports),validated_ranks=sum(row['validated'] for row in ranks),ranks=ranks,per_port=ports,unit=original.get('unit'))
    raise SystemExit(0)

def current_qualification_path():
    if args.get('job_id')=='447a1b93-5793-4e51-9ee3-e2ed3d0a3af5':
        return root/'allgather-job447a/attempt.json'
    return root/('qualification-job-'+args['job_id'][:8])/'attempt.json'

def verify_new_job_qualification():
    import platform
    assert args.get('job_id') in approved_jobs
    record=json.loads(current_qualification_path().read_text())
    assert record['state']=='OUTPUT_VERIFIED'
    if args['job_id']=='447a1b93-5793-4e51-9ee3-e2ed3d0a3af5':
        assert record['operation']=='AllGather' and len(record['rows'])==10 and all(row['check']=='success' for row in record['rows'])
        record=dict(record,successful_sizes=10)
    else:
        assert record['successful_sizes']==8
    identity=record['identity']
    assert identity['job_id']==args['job_id'] and identity['hostname']==platform.node()
    assert identity['boot_id']==Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    assert identity['devices']==list(range(8)) and Path(identity['cann']).name==Path('/usr/local/Ascend/ascend-toolkit/latest').resolve().name
    assert identity['rootinfo_sha256']==hashlib.sha256(Path('/etc/hccl_rootinfo.json').read_bytes()).hexdigest()
    topology=json.loads(Path('/etc/hccl_rootinfo.json').read_text())['topo_file_path']
    assert identity['topology_sha256']==hashlib.sha256(Path(topology).read_bytes()).hexdigest()
    assert hashlib.sha256(Path(record['binary']).read_bytes()).hexdigest()==record['binary_sha256']
    if 'driver_version_file_sha256' in identity:
        assert identity['driver_version_file_sha256']==hashlib.sha256(Path('/usr/local/Ascend/driver/version.info').read_bytes()).hexdigest()
    return record

if args['action']=='run_port_screen':
    import statistics
    verify_new_job_qualification()
    assert revision=='5f16f81befb34e08111852e2a9532929a0f0db4b'
    manifest=json.loads((root/'build-manifest.json').read_text())
    assert manifest['revision']==revision
    for item in manifest['artifacts']:
        assert hashlib.sha256(Path(item['path']).read_bytes()).hexdigest()==item['sha256']
    mode=args['operator_mode']; assert mode in ('fullmesh','hybrid','clos')
    tag=args['run_tag']; assert len(tag)<=40 and all(c.isalnum() or c=='-' for c in tag)
    directory=root/('ports-'+mode+'-'+tag)
    assert not directory.exists(),'Port collection already started; inspect saved state instead of replaying'
    binary=root/'build/tests/collectives'/('test_urma_fullmesh8' if mode=='fullmesh' else 'test_urma_fullmesh_clos8')
    tool=root/'source/tools/collectives/run_alltoall8_port_check.py'
    env=dict(os.environ)
    cann=Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
    libraries=[root/'build/src/collectives',root/'build/src/comm',root/'build/src/diagnostics',cann/'lib64',
               cann/'aarch64-linux/lib64',Path('/usr/local/Ascend/driver/lib64/driver'),Path('/usr/local/Ascend/driver/lib64/common')]
    env['LD_LIBRARY_PATH']=':'.join(str(p) for p in libraries)+':'+env.get('LD_LIBRARY_PATH','')
    env['PATH']='/usr/local/Ascend/driver/tools:'+env.get('PATH','')
    env['ASCEND_GLOBAL_LOG_LEVEL']='3'
    env['ASCEND_RT_VISIBLE_DEVICES']='0,1,2,3,4,5,6,7'
    child_ld_preload = ''
    if 'variant_dir' in args:
        vdir = str(args['variant_dir'])
        assert tag.startswith('j447-cqx') and '/' not in vdir and '..' not in vdir and vdir.startswith('cq-exp-')
        folder = root / vdir
        lib = folder / 'libtilexr-collectives.so'
        obj = folder / 'tilexr/kernels/tilexr_alltoall_urma_fullmesh_clos8_kernel.o'
        assert hashlib.sha256(obj.read_bytes()).hexdigest() == args['linked']
        assert lib.read_bytes() == (root/'build/src/collectives'/lib.name).read_bytes()
        env['LD_LIBRARY_PATH'] = str(folder) + ':' + env['LD_LIBRARY_PATH']
        def resolve_lib_ps(check_env):
            probe = subprocess.run(['/lib/ld-linux-aarch64.so.1','--list',str(binary)],env=check_env,text=True,capture_output=True,timeout=15)
            matches = [line.strip().split(' (')[0].split('=>')[-1].strip() for line in probe.stdout.splitlines() if 'libtilexr-collectives.so' in line]
            return probe.returncode, matches
        initial_ps = resolve_lib_ps(env)
        probe_env = dict(env, LD_PRELOAD=str(lib))
        loaded_ps = resolve_lib_ps(probe_env)
        emit(stage='variant_resolution',initial=initial_ps,loaded=loaded_ps,expected=str(lib))
        assert loaded_ps == (0,[str(lib)]),'Variant library not uniquely resolved'
        child_ld_preload = str(lib)
        env['TILEXR_CHILD_LD_PRELOAD'] = child_ld_preload
    else:
        env['ASCEND_PROCESS_LOG_PATH']=str(directory/'plog')
    iterations=int(args.get('screen_iterations',20000));samples=int(args.get('screen_samples',3))
    workers=int(args.get('screen_workers',32));screen_timeout=int(args.get('screen_timeout',300))
    assert 1<=iterations<=100000 and 1<=samples<=10 and 1<=workers<=64 and 30<=screen_timeout<=900
    screen_weights = args.get('weights', [0, 6, 2] if mode == 'clos' else [7, 6, 2])
    assert isinstance(screen_weights, list) and len(screen_weights) == 3 and all(type(w) is int and 0 <= w <= 127 for w in screen_weights) and sum(screen_weights) > 0
    cli_mode = mode
    if mode == 'clos' or child_ld_preload:
        tool_src = tool.read_text(encoding='utf-8')
        if mode == 'clos':
            assert "selected = ('fullmesh',) if mode == 'fullmesh' else ('fullmesh', 'clos6', 'clos2')" in tool_src
            assert "all(0 < w <= 127 for w in args.weights)" in tool_src
            tool_src = tool_src.replace(
                "selected = ('fullmesh',) if mode == 'fullmesh' else ('fullmesh', 'clos6', 'clos2')",
                "selected = ('clos6', 'clos2')"
            ).replace(
                "all(0 < w <= 127 for w in args.weights)",
                "all(0 <= w <= 127 for w in args.weights) and sum(args.weights) > 0"
            )
            cli_mode = 'hybrid'
        if child_ld_preload:
            anchor = "env['TILEXR_KERNEL_VARIANT'] = OPERATORS[args.mode]"
            assert anchor in tool_src
            tool_src = tool_src.replace(
                anchor,
                anchor + "\n    if os.environ.get('TILEXR_CHILD_LD_PRELOAD'): env['LD_PRELOAD'] = os.environ['TILEXR_CHILD_LD_PRELOAD']\n    env['ASCEND_PROCESS_LOG_PATH'] = str(args.output / 'plog')"
            )
        tool = root / ('tool-screen-' + mode + '-' + tag + '.py')
        tool.write_text(tool_src, encoding='utf-8')
    command=[sys.executable,str(tool),'--binary',str(binary),'--mode',cli_mode,'--rootinfo','/etc/hccl_rootinfo.json',
             '--output',str(directory),'--peer-bytes','134217728','--iterations',str(iterations),'--samples',str(samples),'--workers',str(workers),
             '--timeout',str(screen_timeout),'--weights',str(screen_weights[0]),str(screen_weights[1]),str(screen_weights[2]),'--chunk-kib','2048','--payload-batch','8' if mode=='fullmesh' else ('1' if tag=='j447-hybrid-b1-20k' else '4')]
    with (root/('port-screen-'+mode+'-'+tag+'.log')).open('w') as log:
        process=subprocess.Popen(command,stdout=log,stderr=subprocess.STDOUT,env=env,start_new_session=True)
        try: exit_code=process.wait(timeout=screen_timeout+70)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGINT)
            try: exit_code=process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=10);exit_code=process.returncode
    path=directory/'summary.json'
    if not path.is_file():
        emit(stage='port_screen',status='NO_SUMMARY',operator_mode=mode,exit_code=exit_code,report=str(path))
        raise SystemExit(1)
    report=json.loads(path.read_text())
    port_results=report.get('port_results',[])
    groups=[]
    for role in ('fullmesh','clos6','clos2'):
        rows=[r for r in port_results if r['role']==role]
        if not rows: continue
        groups.append(dict(role=role,endpoints=len(rows),
            TX_min=min(r['TX']['min'] for r in rows),TX_mean=statistics.mean(r['TX']['mean'] for r in rows),TX_max=max(r['TX']['max'] for r in rows),
            RX_min=min(r['RX']['min'] for r in rows),RX_mean=statistics.mean(r['RX']['mean'] for r in rows),RX_max=max(r['RX']['max'] for r in rows)))
    expected=56 if mode=='fullmesh' else (64 if mode=='clos' else 120)
    verified=exit_code==3 and report.get('status')=='UNQUALIFIED_NO_BASELINE' and report.get('functional_check')=='PASS' and len(port_results)==expected
    emit(stage='port_screen',status='COLLECTION_VERIFIED' if verified else 'FAIL',operator_mode=mode,exit_code=exit_code,
         bandwidth_qualification=report.get('status'),functional_check=report.get('functional_check'),physical_endpoints=len(port_results),
         iterations=iterations,samples_per_port=samples,sampling_workers=workers,
         sample_count=len(report.get('samples',[])),active_window_samples=sum(bool(r.get('active_window')) for r in report.get('samples',[])),
         unit=report.get('unit'),groups=groups,per_port=port_results,occupancy_after=report.get('occupancy_after'),
         error=report.get('error'),execution_error=report.get('execution_error'),report=str(path))
    if not verified: raise SystemExit(1)
    raise SystemExit(0)

if args['action'] in ('run_smoke','run_wire_sample'):
    import re
    import socket
    import time
    wire=args['action']=='run_wire_sample'
    if args.get('job_id'):
        qualification=current_qualification_path()
        q=verify_new_job_qualification()
    else:
        # 同一主机、设备子集和 CANN 的资格记录跨候选提交复用，不重新运行 HCCL。
        qualified_root=root.parent/'urma8p-270faf0ea44a'
        qualification=qualified_root/'qualification-fixed-timeout/attempt.json'
        evidence=(qualified_root/'hccl-qualification-fixed.log').read_text(errors='replace')
        successful=[line for line in evidence.splitlines() if re.match(r'^\s*[0-9]+\s*\|.*\|\s*success\s*$',line)]
        assert len(successful)==8 and 'HcclGetRootInfo failed' not in evidence, 'Qualification output not verified'
        q=json.loads(qualification.read_text())
        assert q['state']=='OUTPUT_VERIFIED' and q['successful_sizes']==8
        assert hashlib.sha256(Path(q['binary']).read_bytes()).hexdigest()==q['binary_sha256']
    assert Path('/usr/local/Ascend/ascend-toolkit/latest').resolve().name=='cann-9.2.2'
    manifest=json.loads((root/'build-manifest.json').read_text())
    assert manifest['revision']==revision
    for item in manifest['artifacts']:
        assert hashlib.sha256(Path(item['path']).read_bytes()).hexdigest()==item['sha256']
    device=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
    assert device.returncode==0 and device.stdout.count('No running processes found in NPU')==8,'Devices not all idle'
    peer_bytes=int(args.get('peer_bytes',512))
    assert 0<peer_bytes<=134217728 and peer_bytes%4==0
    checks=int(args.get('checks',8)); warmup=int(args.get('warmup',2))
    iterations=int(args.get('iterations',3)); batches=int(args.get('batches',1))
    run_seconds=int(args.get('run_seconds',120))
    long_control=(not wire and (args.get('run_tag','').startswith('j447-cqx') or args.get('run_tag') in ('j447-cq-control20k','j447-wrap-'+str(iterations),'j447-path-f','j447-path-f6','j447-path-f2','j447-path-b8','j447-eq-small6','j447-eq-small2','j447-eq-only6','j447-eq-b1','j447-barrier-0','j447-barrier-1','j447-barrier-2','j447-barrier-3','j447-barrier-4','j447-barrier-5','j447-barrier-6','j447-barrier-7','j447-barrier-8','j447-barrier-9')) and args.get('operator_mode')=='hybrid'
                  and args.get('job_id')=='447a1b93-5793-4e51-9ee3-e2ed3d0a3af5' and batches==1)
    assert checks==8 and 0<=warmup<=10 and 1<=iterations<=(4000 if wire else 20000 if long_control else 30) and 1<=batches<=3
    assert 120<=run_seconds<=300
    chunk_kib=int(args.get('chunk_kib',64)); payload_batch=int(args.get('payload_batch',16))
    assert 1<=chunk_kib<=65535 and 1<=payload_batch<=128
    tag=args.get('run_tag','')
    assert not tag or (len(tag)<=40 and all(c.isalnum() or c=='-' for c in tag))
    sample_targets=[]
    if wire:
        import shutil
        assert revision in ('77df821ed73cc9305bc6a3e6099cad7ad6cf36b9','a1d60e792018f76bba6054d2f7b715a8820ef1c9') and shutil.which('hccn_tool')
        assert peer_bytes==134217728 and batches==1 and args.get('require_device_status') and tag
        sampling_mode=args.get('operator_mode','fullmesh')
        if sampling_mode=='fullmesh': assert iterations==2000 and chunk_kib==2048 and payload_batch==8
        else:
            assert sampling_mode=='hybrid' and iterations==4000 and revision.startswith('a1d60e79')
            assert all(w>0 for w in args.get('weights',[7,6,2]))
        rootinfo=json.loads(Path('/etc/hccl_rootinfo.json').read_text())
        for rank in rootinfo['rank_list']:
            device_id=int(rank['device_id'])
            if device_id not in (0,4): continue
            for level in rank['level_list']:
                for address in level['rank_addr_list']:
                    if address.get('addr_type')!='EID': continue
                    ports=address.get('ports',[])
                    if level.get('net_layer')==0 and len(ports)==1: role='fullmesh'
                    elif level.get('net_type')=='CLOS' and len(ports) in (2,6): role='clos'+str(len(ports))
                    else: continue
                    if sampling_mode=='fullmesh' and role!='fullmesh': continue
                    for name in ports:
                        udie,port=map(int,name.split('/'))
                        sample_targets.append(dict(device=device_id,udie=udie,port=port,role=role))
        assert len(sample_targets)==(14 if sampling_mode=='fullmesh' else 30)
        assert len({(x['device'],x['udie'],x['port']) for x in sample_targets})==len(sample_targets)
    run_dir=root/('smoke-'+str(peer_bytes)+('-'+tag if tag else ''))
    run_dir.mkdir()
    (run_dir/'qualification-reuse.json').write_text(json.dumps(dict(record=str(qualification),binary_sha256=q['binary_sha256'],successful_sizes=q.get('successful_sizes',8))))
    env=dict(os.environ)
    cann=Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
    libraries=[root/'build/src/collectives',root/'build/src/comm',root/'build/src/diagnostics',
               cann/'lib64',cann/'aarch64-linux/lib64',Path('/usr/local/Ascend/driver/lib64/driver'),
               Path('/usr/local/Ascend/driver/lib64/common')]
    env['LD_LIBRARY_PATH']=':'.join(str(p) for p in libraries)+':'+env.get('LD_LIBRARY_PATH','')
    env.update(TILEXR_KERNEL_VARIANT='urma_fullmesh8',TILEXR_FULLMESH8_CHUNK_KIB=str(chunk_kib),
               TILEXR_FULLMESH8_BATCH=str(payload_batch),TILEXR_ENABLE_UDMA='1',TILEXR_ENABLE_CREDIT_IPC='1',
               TILEXR_ENABLE_SDMA='1',TILEXR_UDMA_SHARED_QP_COUNT='39',TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT='16',
               ASCEND_RT_VISIBLE_DEVICES='0,1,2,3,4,5,6,7',ASCEND_GLOBAL_LOG_LEVEL='3',
               ASCEND_PROCESS_LOG_PATH=str(run_dir/'plog'))
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
    env['TILEXR_COMM_ID']='127.0.0.1:'+str(port)
    operator_mode=args.get('operator_mode','fullmesh')
    operators={'fullmesh':('test_urma_fullmesh8','urma_fullmesh8'),
               'hybrid':('test_urma_fullmesh_clos8','urma_fullmesh_clos8'),
               'control':('test_urma_alltoall8_control','alternating_control')}
    assert operator_mode in operators
    weights=args.get('weights',[7,6,2])
    assert isinstance(weights,list) and len(weights)==3 and all(type(w) is int and 0<=w<=127 for w in weights) and sum(weights)>0
    env.update(TILEXR_HYBRID8_CHUNK_KIB=str(chunk_kib),TILEXR_HYBRID8_BATCH=str(payload_batch),
               TILEXR_HYBRID8_FULLMESH_WEIGHT=str(weights[0]),TILEXR_HYBRID8_CLOS6_WEIGHT=str(weights[1]),
               TILEXR_HYBRID8_CLOS2_WEIGHT=str(weights[2]))
    wait_iterations=int(args.get('wait_iterations',100000000))
    assert 1<=wait_iterations<=100000000
    env['TILEXR_HYBRID8_WAIT_ITERATIONS']=str(wait_iterations)
    if operator_mode=='hybrid': env['TILEXR_KERNEL_VARIANT']='urma_fullmesh_clos8'
    binary=root/'build/tests/collectives'/operators[operator_mode][0]
    assert binary.is_file()
    if 'barrier' in args or 'variant_dir' in args:
        if 'variant_dir' in args:
            vdir = str(args['variant_dir'])
            assert long_control and tag.startswith('j447-cqx') and '/' not in vdir and '..' not in vdir and vdir.startswith('cq-exp-')
            folder = root / vdir
        else:
            assert long_control and tag.startswith('j447-barrier-') and args['barrier'] in (0,1) and iterations==400
            folder=root/(('cq-barrier-v2-' if int(tag.split('-')[-1])>=4 else 'cq-barrier-v1-')+str(args['barrier']))
            if tag in ('j447-barrier-8','j447-barrier-9'):
                folder=root/'cq-snapshot-20a5e993'
        lib=folder/'libtilexr-collectives.so'
        obj=folder/'tilexr/kernels/tilexr_alltoall_urma_fullmesh_clos8_kernel.o'
        assert hashlib.sha256(obj.read_bytes()).hexdigest()==args['linked']
        assert lib.read_bytes()==(root/'build/src/collectives'/lib.name).read_bytes()
        env['LD_LIBRARY_PATH']=str(folder)+':'+env['LD_LIBRARY_PATH']
        # 同时验证动态加载器解析到的唯一 collectives 库，避免构建时搜索路径抢先。
        def resolve_lib():
            probe=subprocess.run(['/lib/ld-linux-aarch64.so.1','--list',str(binary)],env=env,text=True,capture_output=True,timeout=15)
            matches=[line.strip().split(' (')[0].split('=>')[-1].strip() for line in probe.stdout.splitlines() if 'libtilexr-collectives.so' in line]
            return probe.returncode,matches
        initial=resolve_lib()
        env['LD_PRELOAD']=str(lib)
        loaded=resolve_lib()
        emit(stage='variant_resolution',initial=initial,loaded=loaded,expected=str(lib))
        assert loaded==(0,[str(lib)]),'Variant library not uniquely resolved'
        (run_dir/'variant.json').write_text(json.dumps(dict(strict=args.get('barrier'),variant_dir=args.get('variant_dir'),linked=args['linked'])))
    processes=[]; handles=[]; samplers=[]; sample_started=False
    def phases():
        begun=[]; ended=[]
        for rank in range(8):
            records=[]
            for line in (run_dir/('rank'+str(rank)+'.log')).read_text(errors='replace').splitlines():
                try: value=json.loads(line)
                except ValueError: continue
                if isinstance(value,dict) and value.get('rank')==rank and value.get('batch')==0:
                    records.append(value)
            begun.append(any(r.get('phase')=='timed_begin' for r in records))
            ended.append(any(r.get('phase')=='timed_end' for r in records))
        return all(begun),any(ended)
    for rank in range(8):
        log=(run_dir/('rank'+str(rank)+'.log')).open('w'); handles.append(log)
        command=[str(binary),str(rank),str(peer_bytes),str(checks),str(warmup),str(iterations),str(batches)]
        processes.append(subprocess.Popen(command,stdout=log,stderr=subprocess.STDOUT,env=env,start_new_session=True))
        (run_dir/'processes.json').write_text(json.dumps(dict(revision=revision,binary=str(binary),pids=[p.pid for p in processes],comm_id=env['TILEXR_COMM_ID'])))
    occupancy=[]
    next_occupancy=0.0
    def sample_occupancy():
        try:
            query=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=8)
            entries=[]
            for line in query.stdout.splitlines():
                columns=[part.strip() for part in line.split('|')[1:-1]]
                if len(columns)<4 or not columns[0].isdigit() or not columns[1].isdigit(): continue
                pid=int(columns[-1]) if columns[-1].isdigit() else int(columns[1])
                entries.append(dict(device=int(columns[0]),pid=pid,owned=pid in {p.pid for p in processes}))
            occupancy.append(dict(seconds=round(time.monotonic()-started,3),query_exit=query.returncode,
                idle_count=query.stdout.count('No running processes found in NPU') if query.returncode==0 else None,
                processes=entries))
        except subprocess.TimeoutExpired:
            occupancy.append(dict(seconds=round(time.monotonic()-started,3),query_exit=None,indeterminate=True))
        (run_dir/'occupancy-samples.json').write_text(json.dumps(occupancy,indent=2))
    started=time.monotonic()
    deadline=started+run_seconds
    outcome='EXITED'
    while any(p.poll() is None for p in processes) or any(s['process'].poll() is None for s in samplers):
        if args.get('watch_occupancy',False) and time.monotonic()>=next_occupancy:
            sample_occupancy(); next_occupancy=time.monotonic()+(0.25 if ('barrier' in args or 'variant_dir' in args) else 5.0)
        if any(p.poll() not in (None,0) for p in processes):
            outcome='FAILED'; break
        if time.monotonic()>deadline:
            outcome='TIMED_OUT'; break
        if wire:
            begun,ended=phases()
            if begun and not ended and not sample_started:
                sample_started=True
                try:
                    # 从当前 RootInfo 获取端口，覆盖两组 UDie 的实际网络角色。
                    for target in sample_targets:
                        device=target['device']; udie=target['udie']; port=target['port']
                        path=run_dir/('wire-'+str(device)+'-'+str(udie)+'-'+str(port)+'.log')
                        handle=path.open('w'); handles.append(handle)
                        command=['hccn_tool','-g','-bandwidth','-i',str(device),'-u',str(udie),'-p',str(port),'-time','1000']
                        process=subprocess.Popen(command,stdout=handle,stderr=subprocess.STDOUT,start_new_session=True)
                        samplers.append(dict(process=process,path=path,device=device,udie=udie,port=port,role=target['role'],started=time.monotonic()))
                except OSError:
                    outcome='SAMPLER_START_FAILED'; break
            _,ended=phases()
            for sample in samplers:
                if sample['process'].poll() is not None and 'active_window' not in sample:
                    sample['active_window']=not ended and all(p.poll() is None for p in processes)
                if sample['process'].poll() is None and time.monotonic()-sample['started']>15:
                    outcome='SAMPLER_TIMED_OUT'
            if outcome!='EXITED': break
        time.sleep(0.2)
    if outcome!='EXITED':
        owned=processes+[s['process'] for s in samplers]
        for process in owned:
            if process.poll() is None:
                os.killpg(process.pid,signal.SIGTERM)
        for process in owned:
            try: process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid,signal.SIGKILL); process.wait(timeout=8)
    for log in handles: log.close()
    rows=[]; errors=[]
    for rank,process in enumerate(processes):
        text=(run_dir/('rank'+str(rank)+'.log')).read_text(errors='replace')
        parsed=[]
        for line in text.splitlines():
            try: value=json.loads(line)
            except ValueError: continue
            if isinstance(value,dict) and value.get('rank')==rank: parsed.append(value)
        valid=process.returncode==0 and any(r.get('correctness')=='PASS' for r in parsed) and any(r.get('release')=='PASS' for r in parsed)
        performance=[r for r in parsed if 'mean_us' in r]
        if 'operator_mode' in args:
            valid=valid and any(r.get('correctness')=='PASS' and r.get('operator')==operators[operator_mode][1] for r in parsed)
            valid=valid and all(r.get('operator')==operators[operator_mode][1] for r in performance)
        if args.get('require_device_status',False):
            valid=valid and len(performance)==batches and all(r.get('device_status')=='PASS' and r.get('check')=='PASS' for r in performance)
        rows.append(dict(rank=rank,exit_code=process.returncode,validated=valid,records=parsed))
        if not valid:
            selected=[line[:500] for line in text.splitlines() if any(t in line.lower() for t in ('error','fail','not support','invalid'))]
            errors.append(dict(rank=rank,excerpts=selected[-4:]))
    wire_rows=[]
    for sample in samplers:
        text=sample['path'].read_text(errors='replace')
        values={direction:float(value) for direction,value in re.findall(r'Bandwidth\s+(TX|RX):\s*([0-9.]+)\s+MB/sec',text)}
        wire_rows.append(dict(device=sample['device'],udie=sample['udie'],port=sample['port'],role=sample['role'],
            query_exit=sample['process'].returncode,active_window=sample.get('active_window',False),
            unit='MB/sec (tool output)',values=values))
    wire_valid=not wire or (len(wire_rows)==len(sample_targets) and all(r['query_exit']==0 and r['active_window'] and
               set(r['values'])=={'TX','RX'} for r in wire_rows))
    report=dict(revision=revision,peer_bytes=peer_bytes,operator_mode=operator_mode,weights=weights,chunk_kib=chunk_kib,payload_batch=payload_batch,wait_iterations=wait_iterations,outcome=outcome,ranks=rows,errors=errors,
                sampled=wire,wire_valid=wire_valid,wire_rows=wire_rows,occupancy_samples=occupancy)
    (run_dir/'summary.json').write_text(json.dumps(report,indent=2))
    emit(stage='candidate_smoke',status='PASS' if all(r['validated'] for r in rows) and wire_valid else 'FAIL',
         peer_bytes=peer_bytes,operator_mode=operator_mode,weights=weights,ranks=rows,errors=errors,sampled=wire,wire_valid=wire_valid,wire_rows=wire_rows,occupancy_samples=occupancy,report=str(run_dir/'summary.json'))
    if not all(r['validated'] for r in rows) or not wire_valid: raise SystemExit(1)
    raise SystemExit(0)

if args['action'] == 'qualify_hccl_fixed_timeout':
    import shlex
    previous=root/'qualification/attempt.json'
    record=json.loads(previous.read_text())
    assert record['state']=='OUTPUT_CHECK_FAILED' and record.get('reason')=='HcclGetRootInfo failed despite zero process exit'
    record['diagnosis']='Harness set HCCL_CONNECT_TIMEOUT=60 outside supported [120,7200]; initialization rejected before communication'
    previous.write_text(json.dumps(record,indent=2))
    fixed=root/'qualification-fixed-timeout'
    fixed.mkdir()
    binary=Path(record['binary'])
    assert hashlib.sha256(binary.read_bytes()).hexdigest()==record['binary_sha256']
    device=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
    assert device.returncode==0 and device.stdout.count('No running processes found in NPU')==8,'Devices not idle'
    corrected=dict(record)
    corrected.update(state='STARTING',correction='Unset invalid harness timeout overrides; use vendor defaults; outer process deadline remains 180s')
    attempt=fixed/'attempt.json'
    with attempt.open('x') as f:
        json.dump(corrected,f,indent=2)
    launch='set -eo pipefail\nsource /usr/local/Ascend/ascend-toolkit/set_env.sh\n'
    launch+='export LD_LIBRARY_PATH=/usr/local/openmpi/lib:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${LD_LIBRARY_PATH:-}\n'
    launch+='unset HCCL_CONNECT_TIMEOUT HCCL_EXEC_TIMEOUT\n'
    launch+=shlex.join(record['argv'])+'\n'
    try:
        execute(launch,'hccl-qualification-fixed',180)
    except SystemExit:
        corrected['state']='FAILED_OR_TIMED_OUT'
        attempt.write_text(json.dumps(corrected,indent=2))
        raise
    text=(root/'hccl-qualification-fixed.log').read_text(errors='replace')
    lines=[line[:500] for line in text.splitlines() if any(t in line.lower() for t in ('success','error','fail','rank','check'))]
    corrected['state']='EXITED_ZERO_REQUIRES_OUTPUT_REVIEW'
    attempt.write_text(json.dumps(corrected,indent=2))
    emit(stage='hccl_corrected_invocation_evidence',diagnostic_completed=True,
         relevant_output=lines[-28:],binary_sha256=record['binary_sha256'],
         attempt=str(attempt),output_log=str(root/'hccl-qualification-fixed.log'))
    raise SystemExit(0)

if args['action'] == 'inspect_rootinfo_logs':
    import re
    log = root/'hccl-qualification.log'
    stamp = log.stat().st_mtime
    candidates = []
    for directory in (Path('/root/ascend/log/debug/plog'), Path('/root/ascend/log/run/plog')):
        if directory.is_dir():
            for path in directory.iterdir():
                if path.is_file() and abs(path.stat().st_mtime-stamp) < 180:
                    candidates.append(path)
    candidates.sort(key=lambda p:abs(p.stat().st_mtime-stamp))
    rows = []
    for path in candidates[:8]:
        with path.open('rb') as stream:
            stream.seek(max(0,path.stat().st_size-262144))
            text=stream.read().decode('utf-8',errors='replace')
        lines = [line for line in text.splitlines() if any(t in line.lower() for t in
                 ('getrootinfo','get_root_info','root info','rootinfo','[error]'))]
        for line in lines[-4:]:
            line = re.sub(r'(?<![0-9])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![0-9])','<ip>',line)
            rows.append(dict(file=path.name,excerpt=line[:900]))
    binary=root/'qualification/hccl_test/bin/alltoall_test'
    result=subprocess.run(['ldd',str(binary)],capture_output=True,text=True,timeout=10)
    libraries=[line.strip() for line in result.stdout.splitlines() if any(t in line.lower() for t in ('hccl','ascend_hal','runtime','not found'))]
    emit(stage='rootinfo_saved_logs', diagnostic_completed=True, matching_log_files=len(candidates),
         excerpts=rows[:16], relevant_libraries=libraries[:10], operator_executed=False)
    raise SystemExit(0)

if args['action'] == 'inspect_hccl_failure':
    log = root/'hccl-qualification.log'
    text = log.read_text(errors='replace') if log.exists() else ''
    lines = [line[:700] for line in text.splitlines() if any(t in line.lower() for t in
             ('hcclgetrootinfo','error','failed','ret=','ret =','rank','success'))]
    attempt = root/'qualification/attempt.json'
    if attempt.exists() and 'HcclGetRootInfo failed' in text:
        record = json.loads(attempt.read_text())
        record['state']='OUTPUT_CHECK_FAILED'
        record['reason']='HcclGetRootInfo failed despite zero process exit'
        attempt.write_text(json.dumps(record,indent=2))
    emit(stage='hccl_saved_failure', diagnostic_completed=True, relevant_output=lines[:16],
         qualification_state=json.loads(attempt.read_text()).get('state') if attempt.exists() else 'missing',
         operator_executed=False)
    raise SystemExit(0)

if args['action'] == 'qualify_new_job':
    import platform
    import re
    import shlex
    import shutil
    assert args.get('job_id') in approved_jobs
    qualification_label='job-'+args['job_id'][:8]+'-hccl-qualification'
    qualification=root/('qualification-job-'+args['job_id'][:8])
    attempt=qualification/'attempt.json'
    identity=dict(job_id=args['job_id'],hostname=platform.node(),boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                  devices=list(range(8)),cann=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()),
                  rootinfo_sha256=hashlib.sha256(Path('/etc/hccl_rootinfo.json').read_bytes()).hexdigest())
    topology=json.loads(Path('/etc/hccl_rootinfo.json').read_text())['topo_file_path']
    identity['topology_sha256']=hashlib.sha256(Path(topology).read_bytes()).hexdigest()
    for name,path in [('driver','/usr/local/Ascend/driver/version.info'),('firmware','/usr/local/Ascend/firmware/version.info')]:
        if Path(path).is_file(): identity[name+'_version_file_sha256']=hashlib.sha256(Path(path).read_bytes()).hexdigest()
    if attempt.is_file():
        record=json.loads(attempt.read_text())
        assert record.get('identity')==identity,'Qualification environment identity changed'
        emit(stage='new_job_qualification_record',state=record.get('state'),reused=True,attempt=str(attempt))
        assert record.get('state')=='OUTPUT_VERIFIED','Existing attempt is not qualified; do not rerun'
        assert hashlib.sha256(Path(record['binary']).read_bytes()).hexdigest()==record['binary_sha256']
        raise SystemExit(0)
    assert not qualification.exists(),'Incomplete qualification directory requires saved-state inspection'
    qualification.mkdir()
    record=dict(revision=revision,identity=identity,state='BUILDING_TOOL')
    with attempt.open('x') as stream: json.dump(record,stream,indent=2)
    installed=Path('/usr/local/Ascend/cann-9.2.2/tools/hccl_test')
    assert installed.is_dir()
    shutil.copytree(installed,qualification/'hccl_test',symlinks=True)
    setup='set -eo pipefail\nsource /usr/local/Ascend/ascend-toolkit/set_env.sh\n'
    setup+='export LD_LIBRARY_PATH=/usr/local/openmpi/lib:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${LD_LIBRARY_PATH:-}\n'
    execute(setup+'cd '+shlex.quote(str(qualification/'hccl_test'))+'\nmake MPI_HOME=/usr/local/openmpi ASCEND_DIR=/usr/local/Ascend/ascend-toolkit/latest -j8\n','job-'+args['job_id'][:8]+'-hccl-tool-build',240)
    tools=[p for p in (qualification/'hccl_test').rglob('alltoall_test') if p.is_file() and os.access(p,os.X_OK)]
    assert len(tools)==1
    binary=tools[0]
    device=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
    assert device.returncode==0 and device.stdout.count('No running processes found in NPU')==8,'Devices not idle'
    command=['/usr/local/openmpi/bin/mpirun','--allow-run-as-root','--oversubscribe','--bind-to','none','-np','8',str(binary),
             '-p','8','-b','4K','-e','64M','-f','4','-d','int32','-w','3','-n','10','-c','1']
    record.update(state='STARTING',binary=str(binary),binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),argv=command)
    attempt.write_text(json.dumps(record,indent=2))
    try:
        execute(setup+'unset HCCL_CONNECT_TIMEOUT HCCL_EXEC_TIMEOUT\n'+shlex.join(command)+'\n',qualification_label,180)
    except SystemExit:
        record['state']='FAILED_OR_TIMED_OUT';attempt.write_text(json.dumps(record,indent=2));raise
    text=(root/(qualification_label+'.log')).read_text(errors='replace')
    rows=[line.strip() for line in text.splitlines() if re.match(r'^\s*[0-9]+\s*\|.*\|\s*success\s*$',line)]
    passed=len(rows)==8 and 'HcclGetRootInfo failed' not in text
    record.update(state='OUTPUT_VERIFIED' if passed else 'OUTPUT_CHECK_FAILED',successful_sizes=len(rows))
    attempt.write_text(json.dumps(record,indent=2))
    emit(stage='new_job_hccl_qualification',status='PASS' if passed else 'FAIL',identity=identity,
         successful_sizes=len(rows),success_rows=rows,binary_sha256=record['binary_sha256'],argv=command,attempt=str(attempt),
         errors=[line[:500] for line in text.splitlines() if any(w in line.lower() for w in ('error','failed'))][-5:])
    assert passed,'Official HCCL output not verified; stop operator tests'
    raise SystemExit(0)

if args['action'] == 'qualify_hccl':
    import shutil
    qualification = root/'qualification'
    qualification.mkdir()
    installed = Path('/usr/local/Ascend/cann-9.2.2/tools/hccl_test')
    assert installed.is_dir()
    shutil.copytree(installed, qualification/'hccl_test', symlinks=True)
    script = 'set -eo pipefail\nsource /usr/local/Ascend/ascend-toolkit/set_env.sh\n'
    script += 'export LD_LIBRARY_PATH=/usr/local/openmpi/lib:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${LD_LIBRARY_PATH:-}\n'
    script += 'cd '+str(qualification/'hccl_test')+'\n'
    script += 'make MPI_HOME=/usr/local/openmpi ASCEND_DIR=/usr/local/Ascend/ascend-toolkit/latest -j8\n'
    execute(script, 'hccl-tool-build', 240)
    tools = list((qualification/'hccl_test').rglob('alltoall_test'))
    tools = [p for p in tools if p.is_file() and os.access(p, os.X_OK)]
    assert len(tools) == 1, 'Expected one compiled official alltoall_test'
    binary = tools[0]
    device = subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
    assert device.returncode == 0 and device.stdout.count('No running processes found in NPU') == 8, 'Devices are not all idle'
    command = ['/usr/local/openmpi/bin/mpirun','--allow-run-as-root','--oversubscribe','--bind-to','none','-np','8',
               str(binary),'-p','8','-b','4K','-e','64M','-f','4','-d','int32','-w','3','-n','10','-c','1']
    record = dict(revision=revision, binary=str(binary), binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
                  argv=command, devices=list(range(8)), cann='9.2.2', state='STARTING')
    attempt = qualification/'attempt.json'
    with attempt.open('x') as f:
        json.dump(record,f,indent=2)
    import shlex
    launch = 'set -eo pipefail\nsource /usr/local/Ascend/ascend-toolkit/set_env.sh\n'
    launch += 'export LD_LIBRARY_PATH=/usr/local/openmpi/lib:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${LD_LIBRARY_PATH:-}\n'
    launch += 'unset HCCL_CONNECT_TIMEOUT HCCL_EXEC_TIMEOUT\n'
    launch += shlex.join(command)+'\n'
    try:
        execute(launch, 'hccl-qualification', 180)
    except SystemExit:
        record['state']='FAILED_OR_TIMED_OUT'
        attempt.write_text(json.dumps(record,indent=2))
        raise
    text = (root/'hccl-qualification.log').read_text(errors='replace')
    lines = [line[:500] for line in text.splitlines() if any(t in line.lower() for t in ('success','error','fail','rank','check'))]
    record['state']='EXITED_ZERO_REQUIRES_OUTPUT_REVIEW'
    attempt.write_text(json.dumps(record,indent=2))
    emit(stage='hccl_qualification_evidence', diagnostic_completed=True,
         binary_sha256=record['binary_sha256'], argv=command,
         relevant_output=lines[-28:], output_log=str(root/'hccl-qualification.log'), attempt=str(attempt))
    raise SystemExit(0)

if args['action'] == 'inspect_environment':
    roots = [Path('/home/ma-user/work'), Path('/home/ma-user/modelarts/user-job-dir/clock'),
             Path('/root/ascend'), Path('/usr/local/Ascend'), Path('/opt')]
    found = []
    for directory in roots:
        if not directory.is_dir():
            continue
        visited = 0
        for base, dirs, files in os.walk(directory):
            depth = len(Path(base).relative_to(directory).parts)
            dirs[:] = [d for d in dirs if not d.startswith('.') and d not in
                       ('source', 'build', 'candidate', 'site-packages', 'node_modules', 'include', '__pycache__')]
            if depth >= 6:
                dirs[:] = []
            for name in files:
                visited += 1
                lower = name.lower()
                binary = name in ('alltoall_test', 'all_reduce_test', 'mpirun', 'mpiexec')
                record = ('hccl' in lower or 'qualification' in lower or 'alltoall' in lower) and Path(name).suffix.lower() in ('.log', '.json', '.md')
                if (binary or record) and len(found) < 50:
                    found.append(dict(path=str(Path(base)/name), kind='binary' if binary else 'possible_record'))
            if visited >= 10000:
                break
    cache = root/'build/CMakeCache.txt'
    features = []
    if cache.exists():
        for line in cache.read_text().splitlines():
            if line.startswith('TILEXR_') and ('UDMA' in line or 'SDMA' in line) and line.rsplit('=',1)[-1] in ('0','1','ON','OFF','TRUE','FALSE'):
                features.append(line)
    result = subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
    emit(stage='environment_discovery', diagnostic_completed=True,
         possible_qualification_and_tools=found, build_features=features,
         device_query_exit=result.returncode,
         device_summary=[line for line in result.stdout.splitlines() if 'Ascend950' in line or 'No running processes' in line])
    raise SystemExit(0)

if args['action'] == 'inspect_build':
    log = root / 'build.log'
    lines = log.read_text(errors='replace').splitlines() if log.exists() else []
    errors = [line[:500] for line in lines if any(t in line.lower() for t in
              ('error:', 'fatal error', 'cmake error', 'undefined reference', 'not found', 'failed'))]
    emit(stage='saved_build_diagnostic', diagnostic_completed=True,
         log_exists=log.exists(), errors=errors[-10:],
         manifest_exists=(root/'build-manifest.json').exists())
    raise SystemExit(0)

assert args['action'] == 'build'
archive = root / 'candidate.tar.gz'
assert hashlib.sha256(archive.read_bytes()).hexdigest() == args['archive_sha256']
source = root / 'source'
source.mkdir()
with tarfile.open(archive) as package:
    for member in package.getmembers():
        assert not Path(member.name).is_absolute() and '..' not in Path(member.name).parts
    package.extractall(source)
build_script = r'''set -eo pipefail
cd "$TASK_ROOT/source"
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export ASCEND_HOME_PATH=/usr/local/Ascend/ascend-toolkit/latest
export PATH="$ASCEND_HOME_PATH/tools/bisheng_compiler/bin:$ASCEND_HOME_PATH/compiler/ccec_compiler/bin:$PATH"
source scripts/common_env.sh
cmake -S . -B "$TASK_ROOT/build" -DCMAKE_BUILD_TYPE=Release \
 -DTILEXR_BUILD_COLLECTIVES=ON -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF \
 -DTILEXR_BUILD_TESTS=ON -DBUILD_TESTING=ON \
 -DTILEXR_COLLECTIVES_SOC_TYPE=Ascend950DT -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950DT \
 -DTILEXR_COLLECTIVES_ENABLE_PROFILING=OFF
cmake --build "$TASK_ROOT/build" --target test_urma_fullmesh8 --parallel 8
'''
if args.get('hybrid_build',False):
    build_script=build_script.replace('--target test_urma_fullmesh8 --parallel 8',
        '--target test_urma_fullmesh8 test_urma_fullmesh_clos8 test_urma_alltoall8_control --parallel 8')
execute('export TASK_ROOT=' + str(root) + '\n' + build_script, 'build', args.get('timeout', 720))
files = [root/'build/tests/collectives/test_urma_fullmesh8',
         root/'build/src/collectives/libtilexr-collectives.so',
         root/'build/src/collectives/tilexr/kernels/tilexr_alltoall_urma_fullmesh8_kernel.o',
         root/'build/src/comm/libtile-comm.so',
         root/'build/src/diagnostics/libtilexr-diagnostics.so']
if args.get('hybrid_build',False):
    files += [root/'build/tests/collectives/test_urma_fullmesh_clos8',
              root/'build/tests/collectives/test_urma_alltoall8_control',
              root/'build/src/collectives/tilexr/kernels/tilexr_alltoall_urma_fullmesh_clos8_kernel.o']
port_tool=source/'tools/collectives/run_alltoall8_port_check.py'
if port_tool.is_file(): files.append(port_tool)
artifacts = []
for path in files:
    assert path.is_file(), str(path)
    artifacts.append(dict(path=str(path), bytes=path.stat().st_size,
                          sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
if args.get('hybrid_build',False) and revision in ('a1d60e792018f76bba6054d2f7b715a8820ef1c9', '1c431b79f55e981ad40b00cb91cfa2b31046513a'):
    pure=[item for item in artifacts if Path(item['path']).name=='tilexr_alltoall_urma_fullmesh8_kernel.o']
    assert len(pure)==1 and pure[0]['sha256']=='5ad5f3bebdb38d395dae86c4efa2716572e0263ee383be0620ab7394070f0a0c', 'Pure Fullmesh kernel binary differs from verified baseline'
manifest = dict(revision=revision, source_archive_sha256=args['archive_sha256'], artifacts=artifacts, job_id=args.get('job_id'))
(root/'build-manifest.json').write_text(json.dumps(manifest, indent=2))
emit(stage='artifacts', status='PASS', root=str(root), artifacts=artifacts)
