from pathlib import Path
from datetime import datetime,timezone
import ast,json
# Reuse only the already-validated native Windows SSH transport, endpoints and
# key lookup; replace its remote probe with an explicitly read-only CPU probe.
old=Path('runs/ma-clock-4f641ec7-inventory/1/execution/script.py')
assert old.is_file(),'prior verified inventory transport missing'
source=old.read_text(encoding='utf-8')
parsed=ast.parse(source)
assignment=next(n for n in parsed.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='command' for t in n.targets))
remote=ast.literal_eval(assignment.value.args[0].elts[2])
extra='''
import importlib.util
node['python']=__import__('sys').version.split()[0]
node['tools']={k:shutil.which(k) for k in ['python3','g++','cmake','git','bisheng','npu-smi']}
node['python_modules']={k:(str(s.origin) if (s:=importlib.util.find_spec(k)) else None) for k in ['torch','torch_npu']}
if socket.gethostname()=='hyperinstance-q5fbm-00001':
    roots=[]
    for base in ['/usr/local/Ascend','/opt']:
        p=pathlib.Path(base)
        if p.is_dir():
            roots.extend(str(x) for pat in ['*','*/*','*/*/*'] for x in p.glob(pat) if x.is_dir() and (x/'set_env.sh').is_file())
    node['cann_roots']=sorted(set(roots))[:16]
    node['toolkit_metadata']=[]
    for root in node['cann_roots']:
        p=pathlib.Path(root)/'compiler/version.info'
        if p.is_file():node['toolkit_metadata'].append({'root':root,'text':p.read_text()[:1500]})
    result=subprocess.run(['find','/opt','/usr/local','/mnt/sfsturbo/tilexr','-maxdepth','6','-type','f','-name','libtile-comm.so'],capture_output=True,text=True,timeout=25)
    node['tilexr_library_paths']=result.stdout.splitlines()[:24]
    node['memory_gib']=round(int(next(x.split()[1] for x in pathlib.Path('/proc/meminfo').read_text().splitlines() if x.startswith('MemAvailable:')))/1024/1024,1)
'''
marker='print("__CLOCK_NODE__"+json.dumps('
assert marker in remote
before,tail=remote.split(marker,1)
assert tail.endswith('),flush=True)\n')
expression=tail[:-len('),flush=True)\n')]
remote=before+'node='+expression+'\n'+extra+'\nprint("__CLOCK_NODE__"+json.dumps(node),flush=True)\n'
source_lines=source.splitlines(keepends=True)
source=''.join(source_lines[:assignment.lineno-1])+ 'command=shlex.join(["python3","-c",'+repr(remote)+'])\n'+''.join(source_lines[assignment.end_lineno:])
source=source.replace('"ma-clock-4f641ec7-"+name','"ep64-132861d-preflight-"+name')
# Keep CPU environment metadata in per-worker receipt rather than discarding it.
source=source.replace('["hostname","npu_count","idle","busy","indeterminate"]','["hostname","npu_count","idle","busy","indeterminate","python","tools","python_modules"]')
source=source.replace('row["ok"]=True','row["ok"]=True\n        if "cann_roots" in node:row["build_environment"]={k:node[k] for k in ["cann_roots","toolkit_metadata","tilexr_library_paths","memory_gib"]}')
source=source.replace('"ma-clock-4f641ec7-verified-inventory.json"','"ep64-132861d-preflight.json"')
source=source.replace('"scope":"GREEN read-only login/job identity and per-device process occupancy; no workloads, resets, locks, process termination or remote configuration changes"','"scope":"GREEN CPU build environment and occupancy only; no device workload, reset, kill or configuration edits"')
# Verify source is syntactically valid before any remote operation.
compile(source,'ep64-preflight-transport','exec')
exec(compile(source,'ep64-preflight-transport','exec'),{'__name__':'__main__'})
