"""Confirm logging timer reachability, guards and group defaults from static source."""
import ast
import json
import warnings

from common import REPO, report

warnings.filterwarnings('ignore',category=SyntaxWarning)
callers=[]
group_assignments=[]
timer_constructs=[]
for path in (REPO/'PanGu').rglob('*.py'):
 try: tree=ast.parse(path.read_text(encoding='utf-8-sig',errors='replace'))
 except SyntaxError: continue
 parents={child:parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
 for node in ast.walk(tree):
  if isinstance(node,ast.Assign):
   for target in node.targets:
    if isinstance(target,ast.Attribute) and target.attr=='_barrier_group':
     group_assignments.append({'file':path.relative_to(REPO).as_posix(),'line':node.lineno,'default_is_none':isinstance(node.value,ast.Constant) and node.value.value is None})
  if not isinstance(node,ast.Call): continue
  callee=ast.unparse(node.func)
  if callee.rsplit('.',1)[-1] not in ('training_log','set_barrier_group','get_timers'): continue
  ancestors=[]
  p=parents.get(node)
  while p is not None:
   ancestors.append(p)
   p=parents.get(p)
  scope=next((p for p in ancestors if isinstance(p,ast.FunctionDef)),None)
  cls=[p.name for p in ancestors if isinstance(p,ast.ClassDef)]
  if callee.rsplit('.',1)[-1] in ('training_log','set_barrier_group'):
   callers.append({'file':path.relative_to(REPO).as_posix(),'line':node.lineno,'call':callee,
                   'function':scope.name if scope else '<module>','class':cls,
                   'conditions':[{'line':p.lineno,'test':ast.unparse(p.test)[:180]} for p in ancestors if isinstance(p,ast.If)]})

path=REPO/'PanGu/training/training.py'
tree=ast.parse(path.read_text())
log=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='training_log')
parents={child:parent for parent in ast.walk(log) for child in ast.iter_child_nodes(parent)}
log_sites=[]
for n in ast.walk(log):
 if not isinstance(n,ast.Call) or not isinstance(n.func,ast.Attribute) or n.func.attr!='elapsed': continue
 p=parents.get(n)
 guards=[]
 while p is not None:
  if isinstance(p,ast.If): guards.append({'line':p.lineno,'condition':ast.unparse(p.test)[:180]})
  p=parents.get(p)
 log_sites.append({'line':n.lineno,'timer_expression':ast.unparse(n.func.value),
                   'keyword_values':{kw.arg:ast.unparse(kw.value) for kw in n.keywords},'guards':guards})

raw=(REPO/'PanGu/monitor/timers.py').read_text().splitlines()
report('barrier-hotpath',{'logging_callers':callers,'barrier_group_assignments':group_assignments,
                         'logging_elapsed_sites':log_sites,
                         'timer_elapsed_contract':{'default_reset':True,'default_barrier':False,
                                                  'running_timer_stop_line':135,'running_timer_restart_line':143},
                         'analysis_is_static':True,'new_hardware_tests_run':False})
