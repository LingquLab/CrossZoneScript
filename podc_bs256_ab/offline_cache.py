"""Generate all requested kernel variants from the pinned JIT templates, CPU only."""
import copy,hashlib,json,os,re,shlex,shutil,subprocess,tempfile
from pathlib import Path
import cache_tools
from native_key import verifier

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def prepare(task,cann):
 task,cann=Path(task),Path(cann);snapshot=task/'snapshot';cache=task/'jit';cache.mkdir(exist_ok=True)
 cpp=task/'workspace.cpp';exe=task/'workspace'
 geometry='// MegaMoE geometry:' in (snapshot/'csrc/jit_kernels/mega_moe.hpp').read_text()
 cpp.write_text('#include <cstdio>\n#include <initializer_list>\n#include <deep_gemm/layout/mega_moe.hpp>\nint main(){using namespace deep_gemm::mega_moe::layout; for(unsigned bs:{256u}) for(bool dispatch:{true,false}){Workspace w{Config{64,384,1,bs,6,5120,2304},0,dispatch}; std::printf("%u %u %u %u %u %u %llu %llu %u %u %u %u\\n",bs,unsigned(dispatch),BLOCK_M,BLOCK_N,GEOMETRY_K,w.num_max_progress_blocks,(unsigned long long)w.num_aligned_bytes,(unsigned long long)w.dispatch_storage.base,w.dispatch_storage.capacity,w.dispatch_storage.experts,w.dispatch_storage.hidden,return_batch_width(bs));}}\n'.replace('GEOMETRY_K','BLOCK_K' if geometry else '0'))
 with (task/'workspace-build.log').open('w') as log:
  p=subprocess.run([shutil.which('g++') or '/usr/bin/g++','-std=c++20','-I'+str(snapshot/'deep_gemm/include'),str(cpp),'-o',str(exe)],stdout=log,stderr=subprocess.STDOUT,timeout=40)
 assert p.returncode==0,'CPU workspace probe failed: '+str(task/'workspace-build.log')
 rows=[list(map(int,line.split())) for line in subprocess.check_output([str(exe)],text=True).splitlines()]
 template=re.findall(r'std::format\(R"\((.*?)\)"',(snapshot/'csrc/jit_kernels/mega_moe.hpp').read_text(),re.S)
 assert len(template)==1;template=template[0]
 clocks=re.findall(r'jit->compile\("([^"]+)", R"\((.*?)\)"\)',(snapshot/'csrc/jit_kernels/clock_align.hpp').read_text(),re.S)
 assert len(clocks)==2
 version=re.search(r"__version__\s*=\s*['\"]([^'\"]+)",(snapshot/'deep_gemm/__init__.py').read_text())[1]
 layout_text=(snapshot/'deep_gemm/include/deep_gemm/layout/mega_moe.hpp').read_text()
 for name,value in [('PRE_PACKETS',8),('SEND_CORES',32),('EXPERTS',1),('CHUNKS',1)]:
  assert re.search(r'#define DEEP_GEMM_DISPATCH_FAST_'+name+r'\s+'+str(value)+r'(?:\s|$)',layout_text),name
 info=cache_tools.compiler_info(cann)
 config=dict(python_library_root=str(snapshot/'deep_gemm'),extra_signature=version,include_dirs=[str(snapshot/'deep_gemm/include')],include_prefixes=['deep_gemm/'])
 options=dict(optimize_level='2',arch=3510,debug_info=False,dump_asm=False,bisheng_flags=['--cce-aicore-only','-mllvm','-enable-hiipu-vf-loop-unroll','-mllvm','-cce-aicore-dcpreload-args=false'],linker_flags=['-m','aicorelinux','-Ttext','0','--no-mmap-output-file'],extra_bisheng_flags=['--cce-disable-vf-stack-reserved-ubuf','-std=c++20'],extra_linker_flags=[])
 kernels=[]
 for bs,dispatch,bm,bn,bk,progress,workspace,base,capacity,experts,hidden,batch in rows:
  assert batch in (1,4)
  for urma,timer in ([(True,False),(True,True)] if dispatch else ([(False,False),(True,False)] if task.name=='b' else [(False,False)])):
   values=[int(urma),int(urma and batch>1),64,384,1,bs,6,5120,2304,'true',progress,'bfloat16_t','false',str(timer).lower(),0,'false',str(bool(dispatch)).lower(),base,capacity,experts,hidden]
   if '// MegaMoE geometry:' in template:values=[bm,bn,bk]+values
   source=template.format(*values)
   current=copy.deepcopy(options)
   if urma:current['extra_bisheng_flags'].append('-std=c++17')
   kernels.append(('mega_moe',source,current,dict(bs=bs,block_m=bm,combine_urma=urma,packed_combine=bool(urma and batch>1),timer=timer,dispatch_urma=bool(dispatch),combine_version='v0',workspace_bytes=workspace)))
 for name,source in clocks:kernels.append((name,source,copy.deepcopy(options),dict(clock_alignment=True)))
 native=verifier(task,snapshot,cann)
 records=[]
 for name,source,current,labels in kernels:
  meta=dict(compiler_info=info,config=config,compiler_options=current)
  entry=name+'.'+cache_tools.cache_key(source,meta);final=cache/'cache'/entry;final.parent.mkdir(exist_ok=True)
  old_task=Path('/home/hzy/test-runs/pr43-fast-start-ec797c0-compilefix-64p-20261213/faststart')
  old_manifest=json.loads((old_task/'jit/prepared.json').read_text())
  prior=next((e for e in old_manifest['entries'] if e['entry']==entry),None)
  reused=False
  if not (final/'.committed').is_file() and prior and old_manifest['compiler_info']==info:
   old=old_task/'jit/cache'/entry
   assert sha(old/'kernel.o')==prior['sha256'] and (old/'.committed').is_file()
   shutil.copytree(old,final);meta['reused_from']=str(old);(final/'meta.json').write_text(json.dumps(meta,indent=2));reused=True
  if not (final/'.committed').is_file():
   tmp=Path(tempfile.mkdtemp(prefix='offline-',dir=cache));(tmp/'kernel.asc').write_text(source)
   cf,lf=cache_tools.flags(current)
   commands=[[info['path'],*cf,'-I'+str(snapshot/'deep_gemm/include'),'-I'+str(cann/'aarch64-linux/asc/include/adv_api'),str(tmp/'kernel.asc'),'-o',str(tmp/'kernel.rel.o')],[info['linker_path'],*lf,str(tmp/'kernel.rel.o'),'-o',str(tmp/'kernel.o')]]
   with (tmp/'build.log').open('w') as log:
    for argv in commands:
     log.write(shlex.join(argv)+'\n');log.flush();p=subprocess.run(argv,stdout=log,stderr=subprocess.STDOUT,timeout=180)
     assert p.returncode==0,'offline '+entry+' failed; '+str(tmp/'build.log')
   meta['command']=' && '.join(map(shlex.join,commands));(tmp/'meta.json').write_text(json.dumps(meta,indent=2));(tmp/'kernel.rel.o').unlink();(tmp/'.committed').touch();tmp.rename(final)
  cf,lf=cache_tools.flags(current)
  values=[str(final/'kernel.asc'),str(snapshot/'deep_gemm/include'),version,info['version'],info['linker_version'],' '.join(cf),' '.join(lf)]
  assert native(*(v.encode() for v in values)).decode()==entry.split('.',1)[1],'Native/Python cache key mismatch: '+entry
  records.append(dict(entry=entry,sha256=sha(final/'kernel.o'),native_cache_key_verified=True,reused_from_equivalent_snapshot=reused,**labels))
 view=cache_tools.make_guard(cann,cache)
 for name in ['bisheng','ld.lld']:
  assert subprocess.run([str(view/'bin'/name),'--forbidden-compile'],capture_output=True).returncode==78
 manifest=dict(snapshot=str(snapshot),extension_sha256=sha(next((snapshot/'deep_gemm').glob('_C*.so'))),compiler_info=info,entries=records,runtime_cann=str(view),npu_initialized=False,runtime_compile_guard_verified=True,native_cache_key_check='PASS',world=64,batch_sizes=[256],num_experts=384,topk=6,hidden=5120,intermediate_hidden=2304,shared_experts=1,clock_alignment=True,default_fast_start=dict(pre_packets=8,send_cores=32,experts=1,chunks=1))
 (cache/'prepared.json').write_text(json.dumps(manifest,indent=2));return manifest
