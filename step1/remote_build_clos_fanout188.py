"""Compile the pinned UBX Clos benchmark with existing TileXR; no device launch."""
import hashlib,json,os,re,subprocess,sys,time
from pathlib import Path
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);source=root/'source/dispatch/dispatch-release'
receipt=dict(status='RUNNING',device_launch=False,revision=cfg['revision'],host=cfg['host'],root=str(root),cann=cfg['cann'])
def save():(root/'build-result.json').write_text(json.dumps(receipt,indent=2))
def command(label,args,env,timeout):
 with (root/(label+'.log')).open('w') as out:
  p=subprocess.Popen(args,env=env,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
  (root/'build-active.json').write_text(json.dumps(dict(label=label,pid=p.pid)))
  try:rc=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:raise RuntimeError('Build remains running; no signal sent: '+label)
 if rc:
  lines=(root/(label+'.log')).read_text(errors='replace').splitlines()
  receipt['first_errors']=[x[:260] for x in lines if re.search('error:|CMake Error|fatal error|undefined reference',x)][:8]
 assert rc==0,'Build phase failed: '+label
try:
 assert cfg['host']=='90.90.93.188'
 urma=Path('/root/ubx-urma-bandwidth-4b12982867ce/urma-install')
 runtime=Path('/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/runtime-install')
 assert (urma/'include/tilexr/comm/udma/device/api.h').is_file(),'Expected baseline URMA headers absent'
 assert (urma/'lib/libtile-comm.so').is_file() and (runtime/'lib/libtile-comm.so').is_file()
 receipt.update(urma_install=str(urma),runtime_install=str(runtime),urma_library_sha256=hashlib.sha256((urma/'lib/libtile-comm.so').read_bytes()).hexdigest())
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+cfg['cann']+'/set_env.sh >/dev/null 2>&1; env -0']).decode('utf-8',errors='surrogateescape')
 env=dict(x.split('=',1) for x in raw.split('\0') if '=' in x)
 env['LD_LIBRARY_PATH']=str(urma/'lib')+':'+env.get('LD_LIBRARY_PATH','')
 build=root/'build';cmake=['cmake','-S',str(source),'-B',str(build),'-DUBX_EP_SIZE=16','-DUBX_BUILD_HARDWARE_TESTS=ON','-DUBX_BUILD_EP16_FIRST_HOP=ON','-DBUILD_TESTING=OFF','-DTILEXR_INSTALL='+str(runtime),'-DTILEXR_URMA_INSTALL='+str(urma)]
 save();command('configure',cmake,env,120)
 command('compile',['cmake','--build',str(build),'--target','ubx_clos_fanout','-j4'],env,900)
 command('cpu-contracts',['python3','-m','unittest','discover','-s',str(source/'tests/hardware'),'-p','test_clos_fanout.py','-v'],env,60)
 receipt['artifacts']={name:hashlib.sha256((build/name).read_bytes()).hexdigest() for name in ('ubx_clos_fanout','ubx_clos_fanout.o')}
 # 只读保存运行库路由实现及 API 名称，后续用其识别实际端口，不导出原始地址。
 parent=urma.parent
 route_sources=list(parent.glob('*/src/comm/udma/tilexr_udma_transport.cpp'))
 route_sources+=list(parent.glob('*/src/comm/udma/*topology*'))
 receipt['route_source_files']=[str(p) for p in route_sources[:12]]
 inspection=[]
 for p in route_sources[:12]:
  text=p.read_text(errors='replace')
  inspection.append(dict(file=str(p),trace_env_names=sorted(set(re.findall(r'TILEXR_[A-Z0-9_]*(?:TRACE|ROUTE|PORT|TOPOLOGY)[A-Z0-9_]*',text))),topology_resolver='ResolveUDMATopologyEid' in text,port_count_resolver='ResolveUDMAPortCountEid' in text))
 receipt['route_implementation']=inspection
 nm=subprocess.run(['nm','-D','--defined-only',str(urma/'lib/libtile-comm.so')],capture_output=True,text=True,timeout=20)
 receipt['udma_api_exports']=[x.split()[-1] for x in nm.stdout.splitlines() if re.search(r'\bTileXRUDMA',x)][-24:]
 cfg.update(urma_install=str(urma),runtime_install=str(runtime),urma_library_sha256=receipt['urma_library_sha256'],build=str(build))
 (root/'config.json').write_text(json.dumps(cfg,indent=2))
 receipt['status']='BUILD_AND_CPU_CONTRACT_PASS'
except Exception as exc:receipt.update(status='FAIL',error=str(exc)[-350:])
save();out=json.dumps(receipt,separators=(',',':'));assert len(out)<7000;print(out)
sys.exit(0 if receipt['status']=='BUILD_AND_CPU_CONTRACT_PASS' else 1)
