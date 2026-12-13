"""Compare saved source/version hash components against the compiled native verifier."""
import json
from transport import ROOT,CANN,inside

PROBE=r'''import ctypes,json,pathlib,os
import cache_tools
root=pathlib.Path(ROOT_VALUE);task=root/'m256';ready=json.loads((task/'jit/prepared.json').read_text());entry=task/'jit/cache'/ready['entries'][0]['entry'];meta=json.loads((entry/'meta.json').read_text());info=cache_tools.compiler_info(pathlib.Path(CANN_VALUE))
fn=ctypes.CDLL(str(root/'native-cache-key.so')).native_key;fn.argtypes=[ctypes.c_char_p]*7;fn.restype=ctypes.c_char_p
include=str(task/'snapshot/deep_gemm/include');cfg=dict(include_dirs=[include],include_prefixes=['deep_gemm/'])
def one(name,path,signature='',version='',ldversion='',cf='',lf=''):
 values=[str(path),include,signature,version,ldversion,cf,lf];native=fn(*(v.encode() for v in values)).decode()
 compiler=cache_tools.Hash().update(version).update(ldversion).digest()
 python=cache_tools.Hash().update(signature).update(compiler).update(cf).update(lf).update('').update(cache_tools.source_hash(pathlib.Path(path).read_text(),cfg)).digest()
 return dict(name=name,native=native,python=python,matches=native==python)
cf,lf=cache_tools.flags(meta['compiler_options'])
rows=[one('empty','/dev/null'),one('source_only',entry/'kernel.asc'),one('version_only','/dev/null',version=info['version'],ldversion=info['linker_version']),one('flags_only','/dev/null',cf=' '.join(cf),lf=' '.join(lf)),one('signature_only','/dev/null',signature=meta['config']['extra_signature']),one('complete',entry/'kernel.asc',meta['config']['extra_signature'],info['version'],info['linker_version'],' '.join(cf),' '.join(lf))]
headers=[]
for p in (task/'snapshot/deep_gemm/include').rglob('*.hpp'):
 if p.name in ['common.hpp','clock_align.hpp','mega_moe.hpp','copy.hpp']:
  headers.append(one(str(p.relative_to(task/'snapshot')),p))
print(json.dumps(dict(stage='cache_identity_component_diagnostics',components=rows,selected_headers=headers,source_crlf_count=(entry/'kernel.asc').read_bytes().count(b'\r\n'),version_stderr_markers=[line for line in info['version'].splitlines() if 'CCC_' in line or 'Adding argument' in line],npu_operator_launched=False)))
'''

def main():
 probe=PROBE.replace('ROOT_VALUE',repr(ROOT)).replace('CANN_VALUE',repr(CANN))
 code='import os,subprocess,sys\nenv=dict(os.environ);env["LD_LIBRARY_PATH"]='+repr(CANN+'/tools/hcc/aarch64-target-linux-gnu/lib64:')+'+env.get("LD_LIBRARY_PATH","")\nenv["PYTHONPATH"]='+repr(ROOT)+'\np=subprocess.run([sys.executable,"-"],input='+repr(probe)+',capture_output=True,text=True,env=env,timeout=90)\nsys.stdout.write(p.stdout)\nsys.stderr.write(p.stderr)\nraise SystemExit(p.returncode)\n'
 print(json.dumps(inside('7.248.102.57',code,110)))

if __name__=='__main__':main()
