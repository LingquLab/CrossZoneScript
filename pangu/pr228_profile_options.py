"""Read exact existing profiler options, schedule calculations and callback ordering metadata."""
import ast
import pathlib

from common import report

repo=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-pr228-clock-api')
path=repo/'PanGu/training/callback/common_plugin/perf_profiling_callback.py'
tree=ast.parse(path.read_text(encoding='utf-8'))
fields=[]
for node in ast.walk(tree):
 if isinstance(node,(ast.Assign,ast.AnnAssign)):
  text=ast.unparse(node)
  if any(w in text for w in ('self.profile','skip_first','active =','profile_save_path','export_type_dict','profiler_level')):
   fields.append({'line':node.lineno,'assignment':text[:700]})
options=[]
for path in (repo/'PanGu').rglob('*.py'):
 if not any(w in str(path).lower() for w in ('argument','config','callback')): continue
 try: tree=ast.parse(path.read_text(encoding='utf-8'))
 except SyntaxError: continue
 for node in ast.walk(tree):
  if not isinstance(node,ast.Call) or not isinstance(node.func,ast.Attribute) or node.func.attr!='add_argument': continue
  names=[arg.value for arg in node.args if isinstance(arg,ast.Constant) and isinstance(arg.value,str)]
  if any('profile' in name for name in names):
   options.append({'file':str(path.relative_to(repo)),'line':node.lineno,'names':names,
    'settings':{k.arg:ast.unparse(k.value)[:250] for k in node.keywords if k.arg!='help'}})
report('pr228-profile-options',{'callback_assignments':fields,'argument_definitions':options})
