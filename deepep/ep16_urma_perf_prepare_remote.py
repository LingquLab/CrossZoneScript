"""Prepare isolated clock artifacts and inspect retained communication qualification; no kernel launch."""
import hashlib,json,os,pathlib,shutil,subprocess,sys,tarfile
base=pathlib.Path(sys.argv[1]);prefix=base.parents[1]
manifest=json.loads((base/'inputs.json').read_text());logs=base/'prepare-logs';logs.mkdir()

def step(argv,label,timeout=600):
 r=subprocess.run([str(v) for v in argv],capture_output=True,timeout=timeout)
 (logs/(label+'.stdout')).write_bytes(r.stdout);(logs/(label+'.stderr')).write_bytes(r.stderr)
 record={'stage':label,'exit_code':r.returncode}
 if r.returncode:record['tail']=(r.stdout+r.stderr).decode(errors='replace')[-7000:]
 print(json.dumps(record),flush=True)
 assert r.returncode==0,label+' failed'

build=json.loads((base.parent/'compile-result.json').read_text())
assert build['revision']==manifest['revision']
for artifact in build['artifacts']:
 p=pathlib.Path(artifact['path']);assert hashlib.sha256(p.read_bytes()).hexdigest()==artifact['sha256']
for entry in manifest['archives']:
 archive=base/entry['file'];assert hashlib.sha256(archive.read_bytes()).hexdigest()==entry['sha256']
 target=base/'clock-source' if entry['name']=='clock' else base/'clock-source/3rdparty'/entry['name']
 target.mkdir(parents=True,exist_ok=True)
 with tarfile.open(archive) as packed:packed.extractall(target)
clock=base/'clock-source';clock_install=base/'clock-install'
(clock/'.ubx-clock-revision').write_text(manifest['clock_revision'])
step(['cmake','-S',clock,'-B',base/'clock-build','-DCMAKE_BUILD_TYPE=Release',
 '-DCMAKE_INSTALL_PREFIX='+str(clock_install),'-DTILEXR_BUILD_DIAGNOSTICS=ON',
 '-DTILEXR_BUILD_UNITEST=OFF','-DBUILD_TESTING=OFF','-DTILEXR_BUILD_TESTS=OFF',
 '-DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950PR'],'clock-configure')
step(['cmake','--build',base/'clock-build','-j4'],'clock-build')
step(['cmake','--install',base/'clock-build'],'clock-install')
source=base.parent/'source/dispatch/dispatch-release';runtime=pathlib.Path(build['runtime_install'])
step(['cmake','-S',source,'-B',base/'build','-DCMAKE_BUILD_TYPE=Release',
 '-DTILEXR_INSTALL='+str(runtime),'-DUBX_BUILD_ASCEND=ON','-DUBX_BUILD_HARDWARE_TESTS=ON',
 '-DUBX_EP_SIZE=16','-DUBX_RDMA_DEBUG=OFF','-DBUILD_TESTING=OFF','-DUBX_BUILD_CLOCK_CALIBRATOR=ON',
 '-DUBX_CLOCK_TILEXR_SOURCE='+str(clock),'-DUBX_CLOCK_TILEXR_INSTALL='+str(clock_install)],'benchmark-configure')
step(['cmake','--build',base/'build','--target','ubx_ep16_first_hop','ubx_clock_calibrate','ubx_clock_wait_kernel','-j4'],'benchmark-build')
artifacts=[]
for p in [runtime/'lib/libtile-comm.so',clock_install/'lib/libtile-comm.so',clock_install/'lib/libtilexr-diagnostics.so',
 *[base/'build'/v for v in ('ubx_dispatch_ep16.o','ubx_ep16_first_hop','libubx_dispatch_host.so','ubx_clock_calibrate','ubx_clock_wait.o')]]:
 artifacts.append({'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
report=dict(manifest,prepared=True,base=str(base),build=str(base/'build'),source=str(source),
 runtime_install=str(runtime),clock_install=str(clock_install),artifacts=artifacts,device_initialized=False)
(base/'prepare-result.json').write_text(json.dumps(report));print(json.dumps({'record':'prepared',**report}),flush=True)
# Read bounded metadata and filenames to locate prior HCCL Test qualification. Do not run HCCL here.
for name in ('dispatch-hccl-test-receipt.json','dispatch-hccl-test-result.json'):
 p=prefix/name
 if p.is_file():print(json.dumps({'record':str(p),'content':json.loads(p.read_text())}),flush=True)
found=[];visited=0
for start in (pathlib.Path('/root'),pathlib.Path('/tmp')):
 for directory,dirs,files in os.walk(start):
  visited+=1;depth=len(pathlib.Path(directory).relative_to(start).parts)
  dirs[:]=[d for d in dirs if not d.startswith('.') and d not in ('site-packages','node_modules','3rdparty','source','DeepEP','runtime','include','lib','lib64') and not d.startswith(('jit-cache','miniconda','anaconda'))]
  if depth>=4:dirs[:]=[]
  for name in files:
   low=name.lower()
   if any(s in low for s in ('hccl','allreduce','all_reduce','qualification')) and pathlib.Path(name).suffix in ('.json','.log','.txt','.out','.csv'):
    p=pathlib.Path(directory)/name;found.append({'path':str(p),'bytes':p.stat().st_size})
  if visited>9000:break
print(json.dumps({'record':'qualification_candidates','files':found[:100],'total':len(found),'visited':visited}),flush=True)
tools={name:shutil.which(name) for name in ('mpirun','mpiexec','all_reduce_test')}
test=pathlib.Path('/usr/local/Ascend/cann-9.3.0/tools/hccl_test')
print(json.dumps({'record':'official_hccl_test','tools':tools,'binaries':[str(p) for p in test.glob('**/all_reduce_test')][:8]}),flush=True)
