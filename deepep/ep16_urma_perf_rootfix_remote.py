"""Build the fixed runtime's benchmark, verify the real RA loader, then run the approved cases."""
import hashlib,json,os,pathlib,runpy,subprocess,sys
root=pathlib.Path(sys.argv[1]);prefix=root.parent
compiled=json.loads((root/'compile-result.json').read_text())
assert compiled['revision']=='7081ebe3e853bec32fccf37e9beb7fb49ef38282'
base=root/'perf-20261203-03';base.mkdir();logs=base/'build-logs';logs.mkdir()
old=prefix/'tilexr-ep16-batch-93ae1be5cb0f/perf-20261203-01'
previous=json.loads((old/'prepare-result.json').read_text())
clock=old/'clock-source';clock_install=old/'clock-install'
for artifact in previous['artifacts']:
 if str(clock_install) in artifact['path']:
  p=pathlib.Path(artifact['path']);assert hashlib.sha256(p.read_bytes()).hexdigest()==artifact['sha256']
source=root/'source/dispatch/dispatch-release';runtime=root/'runtime-install'
def step(argv,label,env=None):
 r=subprocess.run([str(v) for v in argv],capture_output=True,timeout=600,env=env)
 (logs/(label+'.stdout')).write_bytes(r.stdout);(logs/(label+'.stderr')).write_bytes(r.stderr)
 item={'stage':label,'exit_code':r.returncode}
 if r.returncode:item['tail']=(r.stdout+r.stderr).decode(errors='replace')[-6000:]
 if label=='provider-load':item['output']=r.stdout.decode(errors='replace')[-1800:]
 print(json.dumps(item),flush=True);assert r.returncode==0,label+' failed'
step(['cmake','-S',source,'-B',base/'build','-DCMAKE_BUILD_TYPE=Release',
 '-DTILEXR_INSTALL='+str(runtime),'-DUBX_BUILD_ASCEND=ON','-DUBX_BUILD_HARDWARE_TESTS=ON',
 '-DUBX_EP_SIZE=16','-DUBX_RDMA_DEBUG=OFF','-DBUILD_TESTING=OFF','-DUBX_BUILD_CLOCK_CALIBRATOR=ON',
 '-DUBX_CLOCK_TILEXR_SOURCE='+str(clock),'-DUBX_CLOCK_TILEXR_INSTALL='+str(clock_install)],'benchmark-configure')
step(['cmake','--build',base/'build','--target','ubx_ep16_first_hop','ubx_clock_calibrate','ubx_clock_wait_kernel','-j4'],'benchmark-build')
probe=base/'provider-load.cpp'
probe.write_text('''#include "udma/tilexr_hccp_loader.h"
#include <dlfcn.h>
#include <iostream>
int main(){TileXR::TileXRHccpLoader loader;const int ret=loader.Load();Dl_info info{};
 if(loader.RaInit)dladdr(reinterpret_cast<void*>(loader.RaInit),&info);
 std::cout<<"loader_status="<<ret<<" ra_provider="<<(info.dli_fname?info.dli_fname:"")<<"\\n";
 loader.Unload();return ret==0?0:1;}
''')
step(['g++','-std=c++14','-DTILEXR_LOG_DISABLE_SPDLOG','-I'+str(root/'source/src/comm'),
 '-I'+str(root/'source/src/include'),probe,root/'source/src/comm/udma/tilexr_hccp_loader.cpp',
 '-ldl','-pthread','-o',base/'provider-load'],'provider-compile')
env=dict(os.environ);env['LD_LIBRARY_PATH']=':'.join([str(runtime/'lib'),'/usr/local/Ascend/driver/lib64/driver',env.get('LD_LIBRARY_PATH','')])
step([base/'provider-load'],'provider-load',env)
paths=[runtime/'lib/libtile-comm.so',clock_install/'lib/libtile-comm.so',clock_install/'lib/libtilexr-diagnostics.so',
 *[base/'build'/v for v in ('ubx_dispatch_ep16.o','ubx_ep16_first_hop','libubx_dispatch_host.so','ubx_clock_calibrate','ubx_clock_wait.o')]]
report={'revision':compiled['revision'],'clock_revision':previous['clock_revision'],'prepared':True,
 'base':str(base),'source':str(source),'build':str(base/'build'),'runtime_install':str(runtime),
 'clock_install':str(clock_install),'artifacts':[{'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in paths]}
(base/'prepare-result.json').write_text(json.dumps(report));print(json.dumps({'record':'prepared',**report}),flush=True)
# Fail on Host metadata or initialization before spending time on clock calibration.
step(['g++','-std=c++14','-I'+str(root/'source/src/comm'),root/'ep16_rootinfo_probe.cpp',
 root/'source/src/comm/udma/tilexr_udma_root_info.cpp','-o',base/'rootinfo-probe'],'rootinfo-probe-compile')
step([base/'rootinfo-probe'],'rootinfo-probe')
cann=pathlib.Path('/usr/local/Ascend/cann-9.3.0')
step(['g++','-std=c++14','-I'+str(root/'source/src/include'),'-I'+str(source/'tests/hardware'),
 '-I'+str(cann/'include'),'-I'+str(cann/'pkg_inc'),'-I'+str(cann/'pkg_inc/runtime'),
 root/'ep16_init_probe.cpp','-L'+str(runtime/'lib'),'-L'+str(cann/'lib64'),'-L/usr/local/Ascend/driver/lib64/driver',
 '-Wl,-rpath,'+str(runtime/'lib'),'-ltile-comm','-lascendcl','-lruntime','-ldl','-pthread',
 '-o',base/'init-probe'],'init-probe-compile')
sys.path.insert(0,str(source/'tests/hardware'))
from control_plane import Gate,Handler,Server
from clock_calibration import wait_group
import threading
init_env=dict(env)
for key in list(init_env):
 if key.startswith(('TILEXR_','UBX_')) or key in ('ASCEND_VISIBLE_DEVICES','ASCEND_RT_VISIBLE_DEVICES'):init_env.pop(key,None)
init_env.update(TILEXR_UDMA_ROOTINFO_PATH='/etc/new_hccl_rootinfo.json',TILEXR_LOG_LEVEL='info')
init_records=[]
for index,(devices,route) in enumerate([([0,1,2,3],'topology'),([0,4,8,12],'port_count:4')]):
 probe=prefix/'urma-connect-c8cda59a7ffa'
 r=subprocess.run(['/usr/bin/python3',str(probe/'ops/npu_status.py'),str(probe/'env_list.json'),
  '--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=155)
 report=json.loads(r.stdout);(base/('init-occupancy'+str(index)+'.json')).write_text(json.dumps(report))
 assert r.returncode==0 and report['safe_to_use'], 'init probe blocked by occupied server'
 directory=base/('init-'+str(index));directory.mkdir();control_port=19400+index;comm_port=19300+index*40
 commands=[('rank'+str(rank),[str(base/'init-probe'),str(rank),str(device),str(comm_port),route,str(control_port)])
  for rank,device in enumerate(devices)]
 with Server(('127.0.0.1',control_port),Handler) as server:
  server.gate=Gate(str(control_port),4);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
  try:wait_group(commands,directory,init_env,120)
  finally:server.gate.abort('probe finished');server.shutdown();thread.join()
 for rank in range(4):assert 'INIT_READY rank='+str(rank) in (directory/('rank'+str(rank)+'.log')).read_text()
 init_records.append({'devices':devices,'route':route,'shared_qps_per_rank':36,'passed':True})
 (base/'initialization-result.json').write_text(json.dumps(init_records))
 print(json.dumps({'stage':'initialization','result':init_records[-1]}),flush=True)
sys.argv=[str(root/'ep16_urma_perf_rootfix_run_remote.py'),str(base)]
runpy.run_path(sys.argv[0],run_name='__main__')
