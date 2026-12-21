# 仅在隔离的诊断目录链接对照版本，按正反顺序验证。
from job447a_port_measure import call,local,ssh,subprocess,json,revision
import base64,hashlib
diag='20a5e99379cda615659f5cc301c68a29b1f87d28'
repo=local/'candidate'
subprocess.run(['git','init','-q',str(repo)],check=True)
subprocess.run(['git','-C',str(repo),'fetch','-q','--depth=1','https://github.com/LingquLab/TileXR.git',diag],check=True,timeout=120,capture_output=True)
kernel=subprocess.check_output(['git','-C',str(repo),'show',diag+':src/collectives/kernels/tilexr_alltoall_urma_fullmesh_clos8_kernel.cpp'])
assert hashlib.sha256(kernel).hexdigest()=='17a3ea8bb479e46c7b903e95483f12ecf5781bde536f08ccf0f49961a93227ff'
code=r'''import hashlib,json,re,socket,subprocess,tempfile,tarfile
from pathlib import Path
assert socket.gethostname()=='hyperinstance-q5fbm-00004'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip()=='bc07163e-8f78-4e9f-98cc-e064de5c2183'
base=Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5f16f81befb3')
archive=base/'candidate.tar.gz'
assert hashlib.sha256(archive.read_bytes()).hexdigest()=='a6118117a8802b54feb47d0633b079bd59bafb7300d65835d4191db61a0dc195'
with tempfile.TemporaryDirectory() as d:
 src=Path(d)
 with tarfile.open(archive) as tar:
  for m in tar:
   if not m.isfile() or not m.name.startswith(('include/','src/collectives/kernels/','3rdparty/')):continue
   assert '..' not in Path(m.name).parts
   tar.extract(m,d)
 k=src/'src/collectives/kernels'
 opts='-xcce -O2 -DCATLASS_ARCH=3510 -mllvm -cce-aicore-stack-size=0x8000 -mllvm -cce-aicore-function-stack-size=0x8000 -mllvm -cce-aicore-record-overflow=true -mllvm -cce-aicore-addr-transform -mllvm -cce-aicore-dcci-insert-for-scalar=false --cce-aicore-arch=dav-c310-vec -DTILEXR_GROUPED_KERNEL_VARIANT_64=1 --cce-aicore-only -std=gnu++17'.split()
 cann=Path('/usr/local/Ascend/ascend-toolkit/latest')
 opts+=['-I'+str(cann/p) for p in ['compiler/tikcpp','compiler/tikcpp/tikcfw','compiler/tikcpp/tikcfw/impl','compiler/tikcpp/tikcfw/interface','aarch64-linux/ascendc/include','aarch64-linux/include','aarch64-linux/pkg_inc','aarch64-linux/pkg_inc/runtime']]
 opts+=['-I'+str(p) for p in ['/usr/local/Ascend/driver/kernel/inc',src/'3rdparty',src/'include',k]]
 rows=[]
 import base64
 (k/'tilexr_alltoall_urma_fullmesh_clos8_kernel.cpp').write_bytes(base64.b64decode('KERNEL_DATA'))
 for strict in [0]:
  cmd=['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && exec bisheng "$@"','compile']+opts+['-DTILEXR_HYBRID8_CQ_SNAPSHOT=1']+['-c',str(k/'tilexr_alltoall_urma_fullmesh_clos8_kernel.cpp'),'-o','hy.o']
  r=subprocess.run(cmd,cwd=d,text=True,capture_output=True,timeout=100)
  if r.returncode:raise RuntimeError([x[:180] for x in r.stderr.splitlines() if 'error:' in x][:2] or 'compiler unavailable')
  import struct
  data=(src/'hy.o').read_bytes()
  assert data[:6]==bytes([127,69,76,70,2,1]),'Expected little-endian ELF64'
  offset=struct.unpack_from('<Q',data,40)[0]
  stride,count=struct.unpack_from('<HH',data,58)
  sections=[]
  for i in range(count):
   _,kind,flags,_,pos,size=struct.unpack_from('<IIQQQQ',data,offset+i*stride)
   if kind==1 and flags&4 and size:
    assert pos+size<=len(data)
    sections.append(data[pos:pos+size])
  assert sections,'No executable sections'
  rows.append(dict(strict=strict,section_bytes=list(map(len,sections))[:12],total_bytes=sum(map(len,sections)),digest=hashlib.sha256(b''.join(sections)).hexdigest()))
  import shutil
  lib=base/'build/src/collectives/libtilexr-collectives.so'
  assert hashlib.sha256(lib.read_bytes()).hexdigest()=='4f158a87dea05969c45d9be8a49d6c6c3b8fc7a530abdea0676696d3f80745a9'
  path=base/'cq-snapshot-20a5e993'
  kernels=path/'tilexr/kernels'
  kernels.mkdir(parents=True)
  shutil.copyfile(lib,path/lib.name)
  obj=kernels/'tilexr_alltoall_urma_fullmesh_clos8_kernel.o'
  linker=next(p for p in (cann/'bin/ld.lld',cann/'tools/bisheng_compiler/bin/ld.lld',cann/'bin/cce-ld',cann/'tools/bisheng_compiler/bin/cce-ld') if p.is_file())
  subprocess.run([str(linker),'-m','aicorelinux','-Ttext=0','hy.o','--static','--allow-multiple-definition','-o',str(obj)],cwd=d,check=True,timeout=30)
  rows[-1]['linked']=hashlib.sha256(obj.read_bytes()).hexdigest()
 print(json.dumps(dict(stage='hybrid_codegen',rows=rows)))
'''
r=subprocess.run(ssh+['python3 -'],input=code.replace('KERNEL_DATA',base64.b64encode(kernel).decode()),capture_output=True,text=True,timeout=365)
assert r.returncode==0,r.stderr[-450:]
row=json.loads(r.stdout.splitlines()[-1])
assert row['stage']=='hybrid_codegen'
print(json.dumps(dict(kernel_revision=diag,host_revision=revision,**row)))

import time,re
for _ in range(90):
    if any(f.stat().st_size for f in local.parent.glob('ports-*/j447-cq-b1-after-stdout.log')):break
    time.sleep(5)
else:raise RuntimeError('Pending b1 port check')
from job447a_health import health
before=health()
for i,strict in enumerate([0,0]):
    tag='j447-barrier-'+str(i+8)
    v,rc=call(tag,dict(action='run_smoke',operator_mode='hybrid',weights=[7,6,2],barrier=strict,
        watch_occupancy=True,linked=row['rows'][strict]['linked'],peer_bytes=134217728,checks=8,warmup=10,iterations=400,batches=1,
        run_seconds=180,chunk_kib=2048,payload_batch=4,require_device_status=True,timeout=260))
    if not v or 'ranks' not in v:
        raise RuntimeError(str(v)[:800] if v else 'No structured result')
    assert v['revision']==revision and len(v['ranks'])==8
    for raw in re.findall(r'detail=(\d+)',json.dumps(v['errors']))[:4]:
        x=int(raw)
        if x>>63:print(json.dumps(dict(case=tag,ready=(x>>62)&1,cq_slot=(x>>48)&16383,entry=(x>>32)&65535,sq_tail=(x>>16)&65535,pending=(x>>8)&255,code=x&255)),flush=True)
    samples=v.get('occupancy_samples',[])
    print(json.dumps(dict(case=tag,probes=len(samples),unknown=sum(x.get('query_exit')!=0 for x in samples),all_owned_samples=sum(len(x.get('processes',[]))==8 and all(p['owned'] for p in x['processes']) for x in samples),foreign_devices=sorted({p['device'] for x in samples for p in x.get('processes',[]) if not p['owned']}),strict=strict,status=v['status'],validated=sum(x['validated'] for x in v['ranks']),
        rates=[y['remote_payload_GBps'] for x in v['ranks'] for y in x['records'] if 'remote_payload_GBps' in y],
        errors=re.findall(r'rank=\d+ FAIL device status [a-z0-9= -]+',json.dumps(v['errors']))[:4])),flush=True)
    state,rc=call(tag+'-after',dict(action='inspect_device_availability',timeout=45))
    assert not rc and state['idle_device_count']==8 and not state['processes']

after=health()
both=before.keys() & after.keys()
print(json.dumps(dict(stage='link_counters',matched=len(both),missing=120-len(both),
    changed={k:[before[k],after[k]] for k in sorted(both) if before[k]!=after[k]})))
