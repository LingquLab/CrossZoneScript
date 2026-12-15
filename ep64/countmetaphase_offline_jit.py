"""Compile/link both target JIT variants without loading or launching any kernel."""
import hashlib,json,os,shlex,shutil,subprocess
from pathlib import Path
ROOT=Path.cwd()/'countmetaphase-offline-jit01';ROOT.mkdir(exist_ok=True)
REV='9c124044f70771a50bcc3ac1f5bc7464e34535dd'
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe';SSH=str(native) if native.is_file() else shutil.which('ssh')
CODE=r'''
import hashlib,json,os,subprocess,time
from pathlib import Path
runtime=Path('/dev/shm/codex-megamoe-ep64-countmetaphase-bs256-20261215/runtime')
ready=json.loads((runtime.parent/'runtime-ready.json').read_text());manifest=json.loads((runtime/'manifest.json').read_text());assert ready['revision']==manifest['revision']==REV
for name,sha in manifest['headers'].items():assert hashlib.sha256((runtime/'source'/name).read_bytes()).hexdigest()==sha
root=Path('/dev/shm/codex-megamoe-ep64-countmetaphase-bs256-offline-jit01');assert not root.exists(),'Prior offline build exists; inspect before retry'
root.mkdir();(root/'tmp').mkdir();sdk=Path('/usr/local/Ascend/cann-9.3.0');bisheng=sdk/'bin/bisheng';linker=sdk/'bin/ld.lld'
env=dict(os.environ,ASCEND_HOME_PATH=str(sdk),ASCEND_TOOLKIT_HOME=str(sdk),ASCEND_OPP_PATH=str(sdk/'opp'),ASCEND_AICPU_PATH=str(sdk),CCC_OVERRIDE_OPTIONS='+-U__cpp_concepts',TMPDIR=str(root/'tmp'),ASCEND_PROCESS_LOG_PATH=str(root/'logs'),ASCEND_WORK_PATH=str(root/'work'),LD_LIBRARY_PATH=str(runtime/'compiler-runtime')+':'+str(sdk/'lib64')+':'+os.environ.get('LD_LIBRARY_PATH',''),PATH=str(sdk/'tools/ccec_compiler/bin')+':'+str(sdk/'bin')+':'+os.environ['PATH'])
flags=['-O2','--npu-arch=dav-3510','--cce-aicore-only','-mllvm','-enable-hiipu-vf-loop-unroll','-mllvm','-cce-aicore-dcpreload-args=false','--cce-disable-vf-stack-reserved-ubuf','-std=c++20','-std=c++17','-I'+str(runtime/'source/deep_gemm/include'),'-I'+str(sdk/'aarch64-linux/asc/include/adv_api')]
rows=[]
for timer in (False,True):
 d=root/('timer-on' if timer else 'timer-off');d.mkdir();source=d/'kernel.asc';rel=d/'kernel.rel.o';obj=d/'kernel.o'
 args=['64','384','1','256','6','5120','2304','true','775','bfloat16_t','false',str(timer).lower(),'0','false','true','333487104','256','384','5120']
 body=chr(10).join(['#define DEEP_GEMM_COMBINE_URMA 1','#define DEEP_GEMM_PACKED_COMBINE 1','#include <deep_gemm/mega_moe.hpp>','static void __instantiate() { auto p = reinterpret_cast<void*>(&deep_gemm::mega_moe::mega_moe_impl<'+', '.join(args)+'>); }',''])
 source.write_text(body)
 commands=[[str(bisheng),*flags,str(source),'-o',str(rel)],[str(linker),'-m','aicorelinux','-Ttext','0','--no-mmap-output-file',str(rel),'-o',str(obj)]]
 (d/'commands.json').write_text(json.dumps(commands,indent=2));started=time.monotonic()
 for index,argv in enumerate(commands):
  with (d/(str(index)+'.stdout')).open('wb') as out,(d/(str(index)+'.stderr')).open('wb') as err:p=subprocess.run(argv,cwd=d,env=env,stdout=out,stderr=err,timeout=300)
  assert p.returncode==0,'Offline compile/link failed; retained logs in '+str(d)
 assert obj.is_file() and obj.stat().st_size>0
 rows.append(dict(timer=timer,status='PASS',template_arguments=args,source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),object_sha256=hashlib.sha256(obj.read_bytes()).hexdigest(),object_bytes=obj.stat().st_size,elapsed_seconds=time.monotonic()-started))
report=dict(status='PASS',revision=REV,target_arch='dav-3510',sdk=str(sdk),header_count=len(manifest['headers']),compiler_sha256=hashlib.sha256(bisheng.read_bytes()).hexdigest(),variants=rows,root=str(root),loaded_into_device=False,npu_workload_started=False)
(root/'result.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
'''
p=subprocess.run([SSH,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=15','ep64-57','docker exec deepep_test python3 -c '+shlex.quote('REV='+repr(REV)+'\n'+CODE)],capture_output=True,timeout=720)
(ROOT/'compile.stdout').write_bytes(p.stdout);(ROOT/'compile.stderr').write_bytes(p.stderr)
assert p.returncode==0,'Offline JIT compilation failed; no kernel was loaded or launched, inspect retained logs before retry'
report=json.loads([x for x in p.stdout.decode().splitlines() if x.startswith('{')][-1]);assert report['status']=='PASS' and not report['npu_workload_started']
(ROOT/'result.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
