"""在独立目录构建 PR #271 的固定块长版本，保存 Host/kernel 配对指纹；不启动设备 kernel。"""
import hashlib,json,os,re,shutil,subprocess,time,zipfile
from pathlib import Path
ROOT=Path('/root/.cache/tilexr-pr271-f0e03742/build-1')
assert os.getuid()==0
archive=ROOT/'source.zip';assert hashlib.sha256(archive.read_bytes()).hexdigest()==archive_sha
prior=json.loads((ROOT/'build-result.json').read_text())
assert prior['status']=='FAIL' and prior['stage']=='EXTRACT' and not prior['cases'] and not prior.get('last_step'), 'Unexpected prior effects; inspect before continuation'
(ROOT/'build-result-failed-extract-1.json').write_text(json.dumps(prior,indent=2))
receipt={'status':'RUNNING','kernel_launch':False,'node':node,'root':str(ROOT),'pr_head':'e20a1fde39caac4100d35ff5a9cb915557abd13c','cases':[],'stage':'EXTRACT','started_unix':time.time()}
receipt_path=ROOT/'build-result.json'
def save():receipt_path.write_text(json.dumps(receipt,indent=2))
def run(command,label,env,timeout=600):
 path=ROOT/(label+'.log')
 with path.open('wb') as stream:p=subprocess.run(command,env=env,stdout=stream,stderr=subprocess.STDOUT,timeout=timeout)
 receipt['last_step']={'command':command[:4],'exit':p.returncode,'log':str(path)};save()
 assert p.returncode==0,'Target build failed; inspect saved '+label+' log before any retry'
 return path
save()
try:
 receipt['stage']='EXTRACT_VERIFIED_ARCHIVE';save()
 extracted=ROOT/'package-2';extracted.mkdir(mode=0o700)
 with zipfile.ZipFile(archive) as package:
  assert len(package.infolist())<10000 and sum(i.file_size for i in package.infolist())<100000000
  for info in package.infolist():
   relative=Path(info.filename);assert not relative.is_absolute() and '..' not in relative.parts
   assert (info.external_attr>>16)&0o170000 in (0,0o100000,0o040000)
   target=extracted/relative
   if info.is_dir():target.mkdir(parents=True,exist_ok=True)
   else:target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(package.read(info));target.chmod((info.external_attr>>16)&0o777 or 0o644)
 receipt['stage']='VERIFY_SOURCE_MANIFEST';save()
 manifest=json.loads((extracted/'manifest.json').read_text());assert manifest['commit']==receipt['pr_head']
 original=extracted/'source'
 for relative,digest in manifest['source_files'].items():assert hashlib.sha256((original/relative).read_bytes()).hexdigest()==digest
 benchmark=extracted/'benchmark/benchmark.cpp';assert hashlib.sha256(benchmark.read_bytes()).hexdigest()==manifest['benchmark_sha256']
 source=ROOT/'source-work-2';shutil.copytree(original,source)
 receipt['stage']='SELECT_DRIVER_HEADERS';save()
 cann=Path('/usr/local/Ascend/cann-9.2.0');driver=Path('/usr/local/Ascend/driver');shim=ROOT/'driver-shim-2'
 (shim/'kernel').mkdir(parents=True);(shim/'lib64').mkdir()
 candidates=(driver/'kernel/inc',cann/'aarch64-linux/include/driver')
 headers=next((p for p in candidates if (p/'ascend_hal.h').is_file()),None)
 assert headers is not None,'Neither driver nor toolkit provides ascend_hal.h'
 receipt['driver_header_selection']={'driver_directory_exists':candidates[0].is_dir(),'driver_header_exists':(candidates[0]/'ascend_hal.h').is_file(),'toolkit_header_exists':(candidates[1]/'ascend_hal.h').is_file(),'selected':str(headers)};save()
 assert (headers/'ascend_hal.h').is_file();(shim/'kernel/inc').symlink_to(headers,target_is_directory=True)
 for name in ('driver','common'):
  target=driver/'lib64'/name
  if target.is_dir():(shim/'lib64'/name).symlink_to(target,target_is_directory=True)
 setup='source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1\nexec /usr/bin/env -0'
 captured=subprocess.check_output(['/bin/bash','--noprofile','--norc','-c',setup],timeout=20)
 env=dict(os.environ)
 for item in captured.split(b'\0'):
  if b'=' in item:
   key,value=item.decode().split('=',1)
   if key in ('PATH','LD_LIBRARY_PATH','PYTHONPATH') or key.startswith(('ASCEND_','CANN_','TOOLCHAIN_')):env[key]=value
 env['ASCEND_HOME_PATH']=str(cann);env['ASCEND_DRIVER_PATH']=str(shim)
 env['LD_LIBRARY_PATH']='/usr/local/mpich-4.1.3/lib:'+str(driver/'lib64/driver')+':'+env.get('LD_LIBRARY_PATH','')
 build=ROOT/'build-2';header=source/'src/collectives/kernels/alltoall_mem_common.h'
 original_header=(original/'src/collectives/kernels/alltoall_mem_common.h').read_text()
 assert original_header.count('constexpr uint32_t kPeerBytes = 2048;')==1
 receipt['stage']='CONFIGURE';save()
 run(['cmake','-S',str(source),'-B',str(build),'-DCMAKE_BUILD_TYPE=Release','-DBUILD_TESTING=OFF','-DTILEXR_BUILD_TESTS=OFF','-DTILEXR_BUILD_UNITEST=OFF','-DTILEXR_BUILD_EP=OFF','-DTILEXR_BUILD_COLLECTIVES=ON','-DTILEXR_COLLECTIVES_ENABLE_PROFILING=OFF','-DTILEXR_COLLECTIVES_SOC_TYPE=Ascend950DT','-DTILEXR_BUILD_RDMA=OFF','-DCMAKE_INSTALL_LIBDIR=lib64'],'configure',env,180)
 for total in (32768,1024,2048,4096,8192,16384,65536,131072):
  peer=total//16;assert peer%32==0 and peer>=64 and 2*peer+96<196608
  text=original_header.replace('constexpr uint32_t kPeerBytes = 2048;','constexpr uint32_t kPeerBytes = '+str(peer)+';')
  header.write_text(text)
  receipt.update(stage='BUILD_'+str(total),active_total_bytes=total);save()
  run(['cmake','--build',str(build),'-j','8'],'build-'+str(total),env,600)
  prefix=ROOT/('install-'+str(total))
  run(['cmake','--install',str(build),'--prefix',str(prefix)],'install-'+str(total),env,90)
  library=prefix/'lib64/libtilexr-collectives.so';kernel=prefix/'lib64/tilexr/kernels/tilexr_alltoall_mem_kernel.o'
  assert library.is_file() and kernel.is_file()
  assert hashlib.sha256((source/'src/collectives/kernels/tilexr_alltoall_mem_kernel.cpp').read_bytes()).hexdigest()==manifest['source_files']['src/collectives/kernels/tilexr_alltoall_mem_kernel.cpp']
  row={'total_bytes_per_rank':total,'peer_bytes':peer,'prefix':str(prefix),'original_pr_shape':total==32768,'header_sha256':hashlib.sha256(header.read_bytes()).hexdigest(),'library_sha256':hashlib.sha256(library.read_bytes()).hexdigest(),'kernel_object_sha256':hashlib.sha256(kernel.read_bytes()).hexdigest()}
  if total==32768:assert row['header_sha256']==manifest['source_files']['src/collectives/kernels/alltoall_mem_common.h']
  receipt['cases'].append(row);save()
 prefix=ROOT/'install-32768';executable=ROOT/'pr271_benchmark'
 receipt['stage']='COMPILE_BENCHMARK';save()
 run(['/usr/local/mpich-4.1.3/bin/mpicxx','-std=c++17','-O2',str(benchmark),'-I'+str(prefix/'include'),'-I'+str(cann/'aarch64-linux/include'),'-L'+str(prefix/'lib64'),'-L'+str(cann/'lib64'),'-Wl,-rpath-link,'+str(prefix/'lib64'),'-Wl,-rpath-link,'+str(cann/'lib64'),'-Wl,-rpath-link,'+str(driver/'lib64/driver'),'-ltilexr-collectives','-ltile-comm','-lascendcl','-ldl','-o',str(executable)],'benchmark-build-2',env,120)
 for relative,digest in manifest['source_files'].items():assert hashlib.sha256((original/relative).read_bytes()).hexdigest()==digest
 receipt.update(status='PASS',stage='TARGET_BUILD_COMPLETE',benchmark=str(executable),benchmark_sha256=hashlib.sha256(executable.read_bytes()).hexdigest(),original_sources_unchanged=True,real_target_kernel_compilation=True,cann='9.2.0',soc='Ascend950DT')
 # Return short source evidence for the stock HCCL device-time reporting path.
 common=cann/'tools/hccl_test/common/src/hccl_test_common.cc';lines=common.read_text().splitlines();contracts=[]
 for name in ('print_execution_time','start_profile_device_time_if_needed','end_profile_device_time_if_needed'):
  hits=[i for i,line in enumerate(lines) if 'HcclTest::'+name+'(' in line]
  for i in hits[:1]:
   depth=0;begun=False;body=[]
   for j in range(i,min(len(lines),i+160)):
    body.append((j,lines[j]));depth+=lines[j].count('{')-lines[j].count('}')
    if '{' in lines[j]:begun=True
    if begun and depth==0:break
   selected=[{'line':j+1,'text':line[:300]} for j,line in body if re.search(r'only_device_exec_time|device.*time|time.*device|print.*time|return.*time|PROF',line,re.I)][:6]
   contracts.append({'subject':name,'declaration_line':i+1,'selected_statements':selected})
 if node==0:receipt['hccl_timing_contracts']=contracts
except BaseException as error:
 import traceback
 receipt.update(status='FAIL',error_class=type(error).__name__,error_message=str(error)[:350],error_line=traceback.extract_tb(error.__traceback__)[-1].lineno)
finally:
 receipt['finished_unix']=time.time();save()
print(json.dumps(receipt))
if receipt['status']!='PASS':raise SystemExit(1)
