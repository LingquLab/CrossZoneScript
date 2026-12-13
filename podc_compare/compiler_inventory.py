"""Locate existing C++20 toolchains, preserving exact probe diagnostics; no install."""
import json
from transport import inside,rpc

PROBE=r'''import glob,json,os,pathlib,shutil,subprocess
r=dict(environment={k:os.environ.get(k) for k in ['PATH','CC','CXX']})
def command(argv,timeout=8,input=None):
 try:
  p=subprocess.run(argv,input=input,capture_output=True,text=True,timeout=timeout)
  return dict(exit_code=p.returncode,stdout=p.stdout.splitlines()[:12],stderr=p.stderr.splitlines()[:12])
 except subprocess.TimeoutExpired as e:
  def lines(v):return (v.decode(errors='replace') if isinstance(v,bytes) else v or '').splitlines()[:30]
  return dict(exit_code=None,timed_out=True,stdout=lines(e.stdout),stderr=lines(e.stderr))
roots=[p for p in ['/usr/local','/opt','/assets','/workspace','/home/hzy','/usr/bin','/usr/include/c++'] if pathlib.Path(p).is_dir()]
p=command(['find',*roots,'-maxdepth','5','-type','f','(','-name','g++','-o','-name','g++-*','-o','-name','clang++','-o','-name','format',')'],10)
r['existing_candidate_paths']=p
candidates=[shutil.which(n) for n in ['g++','g++-14','g++-13','clang++','bisheng']]
candidates += [s for s in p.get('stdout',[]) if pathlib.Path(s).name.startswith(('g++','clang++'))]
candidates += glob.glob('/opt/rh/*/root/usr/bin/g++')+glob.glob('/usr/local/*/bin/g++')
r['compiler_probes']=[]
for c in dict.fromkeys(c for c in candidates if c):
 r['compiler_probes'].append(dict(path=c,version=command([c,'--version']),format=command([c,'-std=c++20','-fsyntax-only','-x','c++','-'],input='#include <format>\nint main(){auto s=std::format("{}",1);}\n')))
r['top_level_tool_locations']={p:sorted(str(x) for x in pathlib.Path(p).iterdir())[:35] for p in ['/usr/local','/opt','/assets'] if pathlib.Path(p).is_dir()}
print(json.dumps(r))
'''

def main():
 r=dict(stage='existing_compiler_diagnostics',npu_operator_launched=False,environment_installed=False)
 r['container57']=inside('7.248.102.57',PROBE,100)
 r['host57']=rpc('7.248.102.57',PROBE,100)
 print(json.dumps(r))

if __name__=='__main__':main()
