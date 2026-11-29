"""Read profiler configuration metadata and runtime export capabilities without device work."""
import ast
import pathlib

from common import report,ssh_script

repo=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-pr228-clock-api')
paths=['PanGu/training/callback/common_plugin/perf_profiling_callback.py',
       'PanGu/monitor/timers.py']
metadata=[]
for name in paths:
 tree=ast.parse((repo/name).read_text(encoding='utf-8'))
 for node in ast.walk(tree):
  if not isinstance(node,ast.FunctionDef): continue
  if name.endswith('timers.py') and node.name not in ('__init__','start','stop','elapsed'): continue
  calls=[]
  for call in ast.walk(node):
   if not isinstance(call,ast.Call): continue
   callee=ast.unparse(call.func)
   if any(word in callee for word in ('prof','step','barrier','synchronize','timer')):
    calls.append({'line':call.lineno,'call':callee,'keywords':{k.arg:ast.unparse(k.value)[:160] for k in call.keywords}})
  attrs=sorted({n.attr for n in ast.walk(node) if isinstance(n,ast.Attribute) and isinstance(n.value,ast.Name) and n.value.id=='args'})
  metadata.append({'file':name,'function':node.name,'line':node.lineno,'end_line':node.end_lineno,
                   'signature':ast.unparse(node.args),'args_fields':attrs,'calls':calls[:30]})
report('pr228-profile-inspection',{'model_metadata':metadata,
 'runtime':ssh_script('ma-2','remote_pr228_profile_inspect.py',timeout=60)})
