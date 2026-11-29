"""Add only profiler scopes in an isolated model branch; retain the measured algorithms."""
import ast
import pathlib

from common import report,run

repo=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch')
baseline='77fb09598edd9cd6b426e5fedf75bdf23cd41b2b'
reference=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-pr228-clock-api')
worktree=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-pr228-profile')
branch='experiment/tilexr-pr228-profile'
flags=set()
for path in (reference/'PanGu/utils/arguments').glob('*.py'):
 tree=ast.parse(path.read_text(encoding='utf-8'))
 for call in ast.walk(tree):
  if isinstance(call,ast.Call) and isinstance(call.func,ast.Attribute) and call.func.attr=='add_argument':
   flags.update(a.value for a in call.args if isinstance(a,ast.Constant) and isinstance(a.value,str))
required={'--profile','--profile-ranks','--profile-with-cpu','--profile-step-start','--profile-step-end'}
assert required<=flags, 'Missing expected profiler flags: '+str(sorted(required-flags))
assert not worktree.exists(), 'Existing profiling worktree is preserved'
run(['git','-C',str(repo),'worktree','add','-b',branch,str(worktree),baseline],'profile-model-worktree')
changed=[]
for relative in ('PanGu/training/training.py','PanGu/monitor/timers.py',
                 'PanGu/training/callback/common_plugin/perf_profiling_callback.py'):
 path=worktree/relative
 text=path.read_text(encoding='utf-8')
 tree=ast.parse(text)
 edits=[]
 if relative.endswith('training.py'):
  function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='training_log')
  node=next(n for n in function.body if isinstance(n,ast.If) and 'PANGU_TILEXR_TICK' in ast.unparse(n.test))
  edits.append((node,"f'alignment/interval/step_{iteration}'"))
 elif relative.endswith('timers.py'):
  for cls in tree.body:
   if not isinstance(cls,ast.ClassDef): continue
   for function in cls.body:
    if not isinstance(function,ast.FunctionDef) or function.name not in ('start','stop'): continue
    for node in ast.walk(function):
     if isinstance(node,ast.Expr) and isinstance(node.value,ast.Call) and ast.unparse(node.value.func)=='torch.distributed.barrier':
      edits.append((node,repr('alignment/barrier/'+function.name)))
  assert len(edits)==2
 lines=text.splitlines(keepends=True)
 for node,label in sorted(edits,key=lambda p:p[0].lineno,reverse=True):
  original=lines[node.lineno-1:node.end_lineno]
  indent=' '*node.col_offset
  lines[node.lineno-1:node.end_lineno]=[indent+'with torch.autograd.profiler.record_function('+label+'):\n']+['    '+s for s in original]
 updated=''.join(lines)
 if relative.endswith('perf_profiling_callback.py'):
  old='self.profile_save_base_path = config.profiler_config.profiling_path'
  assert updated.count(old)==1
  updated=updated.replace(old,"self.profile_save_base_path = os.environ['PANGU_PROFILE_OUTPUT_DIR']")
 compile(updated,str(path),'exec')
 path.write_text(updated,encoding='utf-8',newline='\n')
 changed.append(relative)
run(['git','-C',str(worktree),'diff','--check'],'profile-model-diff-check')
run(['git','-C',str(worktree),'add',*changed],'profile-model-add')
run(['git','-C',str(worktree),'-c','user.name=Codex','-c','user.email=codex@openai.com','commit',
     '-m','Annotate interval alignment boundaries for profiler comparison'],'profile-model-commit')
commit=run(['git','-C',str(worktree),'rev-parse','HEAD'],'profile-model-head')
report('pr228-profile-model',{'branch':branch,'commit':commit,'baseline':baseline,'changed_files':changed,
 'annotation_count':3,'profiler_flags_verified':sorted(required),'syntax':'PASS','protected_push':False,
 'stat':run(['git','-C',str(worktree),'show','--format=','--stat','HEAD'],'profile-model-stat')})
