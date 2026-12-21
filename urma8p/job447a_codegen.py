# 在临时目录比较同一源码开启编译屏障前后的设备指令，不占用 NPU。
from job447a_port_measure import ssh,subprocess,json,revision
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
 for strict in [0,1,0]:
  cmd=['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && exec bisheng "$@"','compile']+opts+(['-DTILEXR_UDMA_STRICT_CACHE_BARRIER=1'] if strict else [])+['-c',str(k/'tilexr_alltoall_urma_fullmesh_clos8_kernel.cpp'),'-o','hy.o']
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
 assert rows[0]==rows[2],'Control recompilation differs'
 print(json.dumps(dict(stage='hybrid_codegen',rows=rows,same=rows[0]['digest']==rows[1]['digest'])))
'''
r=subprocess.run(ssh+['python3 -'],input=code,capture_output=True,text=True,timeout=365)
assert r.returncode==0,r.stderr[-450:]
row=json.loads(r.stdout.splitlines()[-1])
assert row['stage']=='hybrid_codegen'
print(json.dumps(dict(revision=revision,**row)))
