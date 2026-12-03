"""Build the fixed runtime's benchmark, verify the real RA loader, then run the approved cases."""
import hashlib,json,os,pathlib,runpy,subprocess,sys
root=pathlib.Path(sys.argv[1]);prefix=root.parent
compiled=json.loads((root/'compile-result.json').read_text())
assert compiled['revision']=='3cb085acf1900dc5459151a1b80f72ec0df99d55'
base=root/'perf-20261203-02';base.mkdir();logs=base/'build-logs';logs.mkdir()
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
sys.argv=[str(root/'ep16_urma_perf_fixed_run_remote.py'),str(base)]
runpy.run_path(sys.argv[0],run_name='__main__')
