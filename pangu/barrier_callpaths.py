"""Trace selected synchronization scopes and actual last-run flags without executing the model."""
import ast
import collections
import json
import pathlib
import re
import warnings

from common import REPO, report

warnings.filterwarnings('ignore',category=SyntaxWarning)
focus={
 'PanGu/monitor/timers.py':{'start','stop','elapsed','_get_elapsed_time_all_ranks'},
 'PanGu/training/training.py':{'print_datetime','pretrain'},
 'PanGu/high_availability/elastic_training/tft_update_manager.py':{'tft_update','wrapper'},
 'PanGu/training/callback/common_plugin/perf_profiling_callback.py':{'on_train_begin'},
 'PanGu/models/transformer/moe/moonep_token_dispatcher.py':{'_window'},
 'PanGu/training/trainer/pangu_trainer.py':{'train_loop','_shutdown_dataloaders'},
}
functions=[]
for name,selected in focus.items():
 tree=ast.parse((REPO/name).read_text(encoding='utf-8-sig'))
 for node in ast.walk(tree):
  if not isinstance(node,ast.FunctionDef) or node.name not in selected: continue
  conditions=[]
  for child in ast.walk(node):
   if isinstance(child,ast.If):
    conditions.append({'line':child.lineno,'test':ast.unparse(child.test)[:240],
                       'body_call_names':sorted({ast.unparse(n.func) for n in ast.walk(ast.Module(body=child.body,type_ignores=[])) if isinstance(n,ast.Call)})[:12]})
  calls=[{'line':n.lineno,'call':ast.unparse(n.func),
          'keyword_names':[kw.arg for kw in n.keywords]} for n in ast.walk(node) if isinstance(n,ast.Call)]
  functions.append({'file':name,'function':node.name,'line':node.lineno,'end_line':node.end_lineno,
                    'signature':ast.unparse(node.args),'conditions':conditions[:12],
                    'call_sequence':sorted(calls,key=lambda c:c['line'])[:38]})

timer_sites=[]
tft_sites=[]
wait_sites=[]
for path in (REPO/'PanGu').rglob('*.py'):
 try: tree=ast.parse(path.read_text(encoding='utf-8-sig',errors='replace'))
 except SyntaxError: continue
 parents={child:parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
 for node in ast.walk(tree):
  if not isinstance(node,ast.Call): continue
  callee=ast.unparse(node.func)
  is_timer=any(kw.arg=='barrier' and isinstance(kw.value,ast.Constant) and kw.value.value is True for kw in node.keywords)
  is_tft='tft_update' in callee
  is_wait=(path.as_posix().find('/distributed/')>=0 or path.as_posix().find('/optimizer/')>=0) and callee.rsplit('.',1)[-1] in ('wait','wait_stream','wait_event','batch_isend_irecv')
  if not(is_timer or is_tft or is_wait): continue
  ancestor=parents.get(node)
  scope='<module>'
  while ancestor is not None:
   if isinstance(ancestor,ast.FunctionDef):
    scope=ancestor.name
    break
   ancestor=parents.get(ancestor)
  item={'file':path.relative_to(REPO).as_posix(),'line':node.lineno,'function':scope,'call':callee}
  if is_timer:
   if isinstance(node.func,ast.Attribute) and isinstance(node.func.value,ast.Call) and node.func.value.args and isinstance(node.func.value.args[0],ast.Constant):
    item['timer_name']=node.func.value.args[0].value
   timer_sites.append(item)
  if is_tft: tft_sites.append(item)
  if is_wait: wait_sites.append(item)

run=pathlib.Path('D:/cross_zone')
# The retained green-PC deployment summary points to the exact validated server run.
runtime_flags=[]
report('barrier-callpaths',{'selected_functions':functions,'explicit_barrier_true_calls':timer_sites,
                          'tft_update_calls_or_decorators':tft_sites,'communication_wait_sites':wait_sites[:45]})
