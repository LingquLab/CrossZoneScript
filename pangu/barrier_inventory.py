"""Read-only synchronization inventory for the pinned Pangu model checkout."""
import ast
import collections
import json
import pathlib
import re

from common import LOGS, REPO, report, run

commit=run(['git','-C',str(REPO),'rev-parse','HEAD'],'barrier-source-head')
assert commit == 'd5bd79bec165945073f96e3518da5d995e0ae706', 'Model baseline changed; stop before comparing revisions'
sites=[]
counts=collections.Counter()
parse_errors=[]
python_files=list((REPO/'PanGu').rglob('*.py'))+[REPO/'launch.py']
for path in python_files:
    try:
        tree=ast.parse(path.read_text(encoding='utf-8-sig',errors='replace'))
    except SyntaxError:
        parse_errors.append(path.relative_to(REPO).as_posix())
        continue
    parents={child:parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    all_calls=sorted((n for n in ast.walk(tree) if isinstance(n,ast.Call)),key=lambda n:n.lineno)
    for node in all_calls:
        callee=ast.unparse(node.func)
        short=callee.rsplit('.',1)[-1]
        if short.lower() not in ('barrier','monitored_barrier','synchronize','wait','wait_stream','wait_event','batch_isend_irecv'):
            continue
        counts[short]+=1
        if short in ('wait','wait_stream','wait_event','batch_isend_irecv'):
            continue
        ancestors=[]
        current=parents.get(node)
        while current is not None:
            ancestors.append(current)
            current=parents.get(current)
        functions=[n for n in ancestors if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))]
        scope=functions[0] if functions else tree
        classes=[n.name for n in reversed(ancestors) if isinstance(n,ast.ClassDef)]
        contexts=[]
        for n in reversed(ancestors):
            if isinstance(n,ast.If):
                symbols=sorted({ast.unparse(a) for a in ast.walk(n.test) if isinstance(a,ast.Attribute)})[:12]
                contexts.append({'kind':'if','line':n.lineno,'symbols':symbols})
            elif isinstance(n,(ast.For,ast.While)):
                contexts.append({'kind':'loop','line':n.lineno})
        previous=[ast.unparse(n.func) for n in all_calls if n.lineno < node.lineno and n.lineno >= getattr(scope,'lineno',0)][-4:]
        following=[ast.unparse(n.func) for n in all_calls if n.lineno > node.lineno and n.lineno <= getattr(scope,'end_lineno',10**9)][:4]
        group=[ast.unparse(k.value)[:140] for k in node.keywords if k.arg=='group']
        sites.append({'file':path.relative_to(REPO).as_posix(),'line':node.lineno,'call':callee,
                      'function':'.'.join(classes+[n.name for n in reversed(functions)]) or '<module>',
                      'function_start':getattr(scope,'lineno',1),'function_end':getattr(scope,'end_lineno',1),
                      'group':group,'control_context':contexts,'preceding_call_names':previous,'following_call_names':following})

kernel_hits=[]
for path in (REPO/'PanGu').rglob('*'):
    if path.suffix not in ('.cpp','.h','.hpp','.asc','.cc'): continue
    text=path.read_text(encoding='utf-8',errors='replace')
    for line_number,line in enumerate(text.splitlines(),1):
        for name in re.findall(r'\b(PipeBarrier|SyncAll|CrossCoreWaitFlag|CrossCoreSetFlag|HcclBarrier|hcclBarrier)\b',line):
            kernel_hits.append({'file':path.relative_to(REPO).as_posix(),'line':line_number,'primitive':name})
active_config={}
for name in ['scripts/example/llm/farescale_gqa.sh']:
    text=(REPO/name).read_text()
    active_config[name]={'visible_devices':list(range(8)),'script_bytes':len(text.encode()),
                         'model_config_path':re.search(r'--model\s+(\S+)',text).group(1)}
all_barriers=[s for s in sites if s['call'].rsplit('.',1)[-1].lower() in ('barrier','monitored_barrier')]
all_syncs=[s for s in sites if s not in all_barriers]
(LOGS/'barrier-inventory-all-sites.json').write_text(json.dumps(sites,indent=2),encoding='utf-8')
export_sites=all_barriers[:120]+all_syncs[:20]
if len(json.dumps(export_sites).encode())>48000:
    export_sites=[{k:v for k,v in site.items() if k not in ('preceding_call_names','following_call_names','control_context')} for site in export_sites]
report('barrier-inventory',{'source_commit':commit,'python_files_scanned':len(python_files),'parse_errors':parse_errors,
       'primitive_counts':dict(counts),'total_barrier_sites':len(all_barriers),'total_device_sync_sites':len(all_syncs),
       'exported_barrier_limit':120,'exported_device_sync_limit':20,
       'synchronization_sites':export_sites,'kernel_primitive_count':len(kernel_hits),
       'kernel_primitives':kernel_hits[:50],'active_example':active_config})
