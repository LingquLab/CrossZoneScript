"""CPU diagnostics: compare exact file bytes, FNV and DeepJIT Parser outputs."""
import json
from transport import ROOT,CANN,inside
CPP=r'''#include <fstream>
#include <iterator>
#include <string>
#include <deep_jit/utils/parser.hpp>
extern "C" const char* source_part(const char* path,const char* includes,int mode){
 static std::string result;std::ifstream file(path);std::string code{std::istreambuf_iterator<char>(file),std::istreambuf_iterator<char>()};
 if(mode==0)result=deep_jit::hash::FNV1a().update(code).get_hex_digest();
 if(mode==1){deep_jit::Parser parser({includes},{"deep_gemm/"});result=parser.parse_into_hash(code);}
 if(mode==2)result=std::to_string(code.size());
 return result.c_str();
}
'''
PROBE=r'''import ctypes,hashlib,json,os,pathlib,subprocess
import cache_tools
root=pathlib.Path(ROOT_VALUE);task=root/'m256';cpp=root/'source-hash-probe.cpp';lib=root/'source-hash-probe.so';cpp.write_text(CPP_VALUE)
p=subprocess.run([CANN_VALUE+'/tools/hcc/bin/aarch64-target-linux-gnu-g++','-std=c++20','-shared','-fPIC','-I'+str(task/'snapshot/third-party/deep-jit/include'),str(cpp),'-ldl','-o',str(lib)],capture_output=True,text=True,timeout=50,env=dict(os.environ,CPATH='/usr/include'))
assert p.returncode==0,p.stderr[-1500:]
fn=ctypes.CDLL(str(lib)).source_part;fn.argtypes=[ctypes.c_char_p,ctypes.c_char_p,ctypes.c_int];fn.restype=ctypes.c_char_p
include=task/'snapshot/deep_gemm/include';ready=json.loads((task/'jit/prepared.json').read_text())
files=[include/'deep_gemm/common.hpp',task/'jit/cache'/ready['entries'][0]['entry']/'kernel.asc']
rows=[]
for path in files:
 raw=path.read_bytes();text=path.read_text();cfg=dict(include_dirs=[str(include)],include_prefixes=['deep_gemm/'])
 rows.append(dict(path=str(path),file_bytes=len(raw),native_bytes=int(fn(str(path).encode(),str(include).encode(),2)),cr_bytes=raw.count(b'\r'),crlf_bytes=raw.count(b'\r\n'),text_reencode_matches=raw==text.encode(),python_raw_hash=cache_tools.Hash().update(raw.decode()).digest(),python_text_hash=cache_tools.Hash().update(text).digest(),native_raw_hash=fn(str(path).encode(),str(include).encode(),0).decode(),python_parser_hash=cache_tools.source_hash(text,cfg),native_parser_hash=fn(str(path).encode(),str(include).encode(),1).decode()))
print(json.dumps(dict(stage='native_source_hash_diagnostics',rows=rows,npu_operator_launched=False)))
'''

def main():
 probe=PROBE.replace('ROOT_VALUE',repr(ROOT)).replace('CANN_VALUE',repr(CANN)).replace('CPP_VALUE',repr(CPP))
 compile(probe,'source_hash_probe','exec')
 code='import os,subprocess,sys\nenv=dict(os.environ,PYTHONPATH='+repr(ROOT)+');env["LD_LIBRARY_PATH"]='+repr(CANN+'/tools/hcc/aarch64-target-linux-gnu/lib64:')+'+env.get("LD_LIBRARY_PATH","")\np=subprocess.run([sys.executable,"-"],input='+repr(probe)+',capture_output=True,text=True,env=env,timeout=95)\nsys.stdout.write(p.stdout)\nsys.stderr.write(p.stderr)\nraise SystemExit(p.returncode)\n'
 print(json.dumps(inside('7.248.102.57',code,110)))

if __name__=='__main__':main()
