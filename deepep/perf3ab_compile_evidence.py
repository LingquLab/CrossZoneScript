"""Read the saved failed compile and probe built-in macros on empty stdin only."""
import json
import shlex
import perf3ab_config
perf3ab_config.configure()
from common import BASE,emit,ssh

REMOTE=r'''
import hashlib,json,pathlib,re,shlex,subprocess
base=pathlib.Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/latest-a83011cb7e8a')
log=base/'perf3ab-wheel.stderr'
lines=log.read_text(errors='replace').splitlines()
indices=[i for i,line in enumerate(lines) if re.search(r'\b(?:fatal )?error:',line)]
assert indices,'no compiler errors in saved log'
first=indices[0]
errors=[]
for i in indices[:8]:
    stack=[x.strip() for x in lines[max(0,i-100):i] if 'In file included from' in x]
    errors.append({'log_line':i+1,'error':lines[i].strip(),'include_stack':stack[-12:],'context':lines[max(0,i-2):i+2]})
commands=[(i,line.strip()) for i,line in enumerate(lines) if re.search(r'(?:/|\b)bisheng(?:\+\+)?\b',line) and ('-xasc' in line or '--npu-arch=' in line)]
near=[{'log_line':i+1,'command':line} for i,line in commands if i<first][-2:]
if not near:near=[{'log_line':i+1,'command':line} for i,line in commands[:2]]
print(json.dumps({'saved_log':str(log),'sha256':hashlib.sha256(log.read_bytes()).hexdigest(),'first_errors':errors,'compile_commands':near,'failed_target_context':[x.strip() for x in lines[max(0,first-160):first] if re.search(r'FAILED:|Building .*object|Generating .*\.(o|obj)|\bfatobj\b',x)][-8:]}),flush=True)
build=base/'DeepEP/build/temp.linux-x86_64-cpython-311/b1eb9630c25c8c15'
# CMake custom commands provide the exact argv even when make omitted VERBOSE output.
if not near:
    candidates=[]
    for p in sorted(build.glob('CMakeFiles/*/build.make')):
        for n,line in enumerate(p.read_text(errors='replace').splitlines(),1):
            if 'bisheng' in line and ('-xasc' in line or '--npu-arch' in line):candidates.append({'file':str(p),'line':n,'command':line.strip()})
    print(json.dumps({'generated_build_commands':candidates[:3]}),flush=True)
cann=pathlib.Path('/usr/local/Ascend/cann-9.2.T101')
roots=[p for p in (cann/'x86_64-linux/asc/include',cann/'include') if p.is_dir()]
r=subprocess.run(['rg','--files',*[str(p) for p in roots]],capture_output=True,text=True,timeout=20,check=True)
files=[pathlib.Path(x) for x in r.stdout.splitlines()]
operators=[p for p in files if p.name=='kernel_operator.h']
entries=[p for p in files if p.name in ('kernel_operator_reg_api.h','reg_api.h','kernel_operator_common.h','micro_api.h','reg_base.h')]
print(json.dumps({'kernel_operator_paths':[str(p) for p in operators],'micro_api_entry_candidates':[str(p) for p in entries]}),flush=True)
def show(path,pattern,max_hits):
    ls=path.read_text(errors='replace').splitlines();stack=[];hits=[]
    for n,line in enumerate(ls):
        s=line.strip()
        if re.match(r'#\s*(?:if|ifdef|ifndef)\b',s):stack.append(s)
        elif re.match(r'#\s*(?:elif|else)\b',s) and stack:stack[-1]=s
        elif re.match(r'#\s*endif\b',s) and stack:stack.pop()
        if re.search(pattern,line) and len(hits)<max_hits:
            a=max(0,n-3);b=min(len(ls),n+5)
            hits.append({'line':n+1,'active_preprocessor_conditions':list(stack),'snippet':[str(i+1)+': '+ls[i] for i in range(a,b)]})
    return {'header':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'matches':hits}
seen=set()
for p in operators+entries:
    real=str(p.resolve())
    if real in seen:continue
    seen.add(real)
    report=show(p,r'MicroAPI|micro_api|reg_api|reg/|__CCE|__NPU|__DAV',5)
    if report['matches']:print(json.dumps(report),flush=True)
# Locate representative namespace declarations within the same installed ASC tree.
search=roots[0]
r=subprocess.run(['rg','-l','-m','1','--glob','*.h',r'namespace\s+(?:AscendC::)?MicroAPI\b',str(search)],capture_output=True,text=True,timeout=25)
namespace_files=[pathlib.Path(x) for x in r.stdout.splitlines() if x.endswith('.h')]
priority=sorted(namespace_files,key=lambda p:(0 if p.name in ('reg_tensor.h','reg_base.h','kernel_operator_reg_api.h') else 1,len(str(p))))
for p in priority[:3]:print(json.dumps(show(p,r'namespace\s+(?:AscendC::)?MicroAPI\b',1)),flush=True)
compiler=cann/'tools/bisheng_compiler/bin/bisheng'
for mode,extra in [('aot-fatobj-driver',[]),('aicore-only',['--cce-aicore-only'])]:
    command=[str(compiler),'-xasc','--npu-arch=dav-3510',*extra,'-std=c++17','-dM','-E','-']
    try:
        r=subprocess.run(command,input='',capture_output=True,text=True,timeout=35)
        macros=[x for x in r.stdout.splitlines() if re.match(r'#define\s+__(?:CCE|NPU|DAV|ASCEND)',x)]
        print(json.dumps({'macro_probe':mode,'command':shlex.join(command),'input':'empty stdin','exit_code':r.returncode,'selected_macros':macros[:90],'stderr':r.stderr[:1600]}),flush=True)
    except subprocess.TimeoutExpired:print(json.dumps({'macro_probe':mode,'command':shlex.join(command),'timed_out':True}),flush=True)
'''
command='source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1; exec /usr/bin/python3 -c '+shlex.quote(REMOTE)
output=ssh('90.90.93.83','timeout 150s bash -c '+shlex.quote(command),'perf3ab-compile-readonly',175)
for line in output.splitlines():
    if line.startswith('{'):emit(json.loads(line))
