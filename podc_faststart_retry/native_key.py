"""Independent CPU verifier using the exact pinned native Parser and hash code."""
import ctypes,os,subprocess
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

def verifier(task,snapshot,cann):
 cpp=task/'native-cache-key.cpp';cpp.write_text(CPP);lib=task/'native-cache-key.so'
 env=dict(os.environ,CPATH='/usr/include')
 runtime=subprocess.check_output([str(cann/'tools/hcc/bin/aarch64-target-linux-gnu-g++'),'-print-file-name=libstdc++.so.6'],text=True).strip()
 with (task/'native-cache-key-build.log').open('w') as log:
  p=subprocess.run([str(cann/'tools/hcc/bin/aarch64-target-linux-gnu-g++'),'-std=c++20','-shared','-fPIC','-I'+str(snapshot/'third-party/deep-jit/include'),str(cpp),'-Wl,-rpath,'+str(__import__('pathlib').Path(runtime).resolve().parent),'-ldl','-o',str(lib)],env=env,stdout=log,stderr=subprocess.STDOUT,timeout=50)
 assert p.returncode==0,'CPU native key verifier failed'
 native=ctypes.CDLL(str(lib)).native_key;native.argtypes=[ctypes.c_char_p]*7;native.restype=ctypes.c_char_p
 return native
