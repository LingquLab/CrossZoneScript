"""Match compiler identity to DeepJIT's combined stdout/stderr; reuse verified ELFs."""
import ctypes,hashlib,json,os,shutil,subprocess,tarfile
from pathlib import Path
import cache_tools
ROOT=Path(__file__).parent;CANN=Path('/usr/local/Ascend/cann-9.3.0.P257')
CPP=r'''#include <fstream>
#include <iterator>
#include <string>
#include <deep_jit/utils/parser.hpp>
extern "C" const char* native_key(const char* source_path,const char* include_dir,const char* sig,const char* version,const char* linker_version,const char* cf,const char* lf){
 static std::string result;std::ifstream file(source_path);std::string code{std::istreambuf_iterator<char>(file),std::istreambuf_iterator<char>()};
 deep_jit::Parser parser({include_dir},{"deep_gemm/"});
 auto compiler=deep_jit::hash::FNV1a().update(version).update(linker_version).get_hex_digest();
 result=deep_jit::hash::FNV1a().update(sig).update(compiler).update(cf).update(lf).update("").update(parser.parse_into_hash(code)).get_hex_digest();return result.c_str();
}
'''

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def main():
 cpp=ROOT/'native-cache-key.cpp';cpp.write_text(CPP);lib=ROOT/'native-cache-key.so'
 cxx=CANN/'tools/hcc/bin/aarch64-target-linux-gnu-g++'
 env=dict(os.environ,CPATH='/usr/include')
 with (ROOT/'native-cache-key-build.log').open('w') as log:
  p=subprocess.run([str(cxx),'-std=c++20','-shared','-fPIC','-I'+str(ROOT/'m256/snapshot/third-party/deep-jit/include'),str(cpp),'-ldl','-o',str(lib)],env=env,stdout=log,stderr=subprocess.STDOUT,timeout=50)
 assert p.returncode==0,'CPU native key verifier failed'
 native=ctypes.CDLL(str(lib)).native_key;native.argtypes=[ctypes.c_char_p]*7;native.restype=ctypes.c_char_p
 info=cache_tools.compiler_info(CANN);builds=[]
 for branch in ['m256','m128']:
  task=ROOT/branch;ready=json.loads((task/'jit/prepared.json').read_text());record=json.loads((task/'prepare-result.json').read_text());old_info=ready['compiler_info'];changes=[]
  manifest=json.loads((task/'snapshot/source-manifest.json').read_text())
  for name,digest in manifest['files'].items():assert sha(task/'snapshot'/name)==digest
  assert sha(next((task/'snapshot/deep_gemm').glob('_C*.so')))==ready['extension_sha256']
  for entry in ready['entries']:
   old=task/'jit/cache'/entry['entry'];source=(old/'kernel.asc').read_text();meta=json.loads((old/'meta.json').read_text())
   assert cache_tools.cache_key(source,meta,legacy_newline_normalization=True)==entry['entry'].split('.',1)[1] and sha(old/'kernel.o')==entry['sha256']
   meta['compiler_info']=info;new_key=cache_tools.cache_key(source,meta);cf,lf=cache_tools.flags(meta['compiler_options'])
   values=[str(old/'kernel.asc'),str(task/'snapshot/deep_gemm/include'),meta['config']['extra_signature'],info['version'],info['linker_version'],' '.join(cf),' '.join(lf)]
   assert native(*(value.encode() for value in values)).decode()==new_key,'Native/Python key mismatch'
   target=task/'jit/cache'/(entry['entry'].split('.',1)[0]+'.'+new_key)
   if target!=old:
    if not target.exists():shutil.copytree(old,target)
    meta['identity_rekeyed_from']=entry['entry'];meta['identity_capture']='DeepJIT: combined compiler stdout/stderr and original header bytes (preserve CRLF)'
    (target/'meta.json').write_text(json.dumps(meta,indent=2))
   assert sha(target/'kernel.o')==entry['sha256'] and (target/'.committed').is_file()
   changes.append(dict(old_entry=entry['entry'],new_entry=target.name,binary_reused=True,native_key_matches=True))
   entry['entry']=target.name
  ready['compiler_info']=info;ready['native_cache_key_check']='PASS';(task/'jit/prepared.json').write_text(json.dumps(ready,indent=2))
  archive=ROOT/(branch+'-prepared.tar.gz')
  with tarfile.open(archive,'w:gz',compresslevel=2) as out:
   out.add(task/'snapshot',arcname=branch+'/snapshot',filter=lambda member:None if '/build/' in member.name or '/__pycache__/' in member.name else member)
   out.add(task/'jit/prepared.json',arcname=branch+'/jit/prepared.json')
   out.add(task/'jit/runtime-cann',arcname=branch+'/jit/runtime-cann')
   for entry in ready['entries']:out.add(task/'jit/cache'/entry['entry'],arcname=branch+'/jit/cache/'+entry['entry'])
  record.update(prepared_cache=ready,archive_sha256=sha(archive),archive_bytes=archive.stat().st_size,cache_identity_correction=changes,native_cache_key_check='PASS',device_recompiled=False)
  (task/'prepare-result.json').write_text(json.dumps(record,indent=2));builds.append(record)
 r=dict(stage='compiler_identity_corrected_offline',pass_=True,branches=builds,npu_operator_launched=False,occupancy_checked=False,compiled_kernel_binaries_reused=True,compiler_version_captured_with_stderr=True,header_crlf_preserved=True)
 (ROOT/'prepare-result.json').write_text(json.dumps(r,indent=2));print(json.dumps(r))

if __name__=='__main__':main()
