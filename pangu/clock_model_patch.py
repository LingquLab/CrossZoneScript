"""Apply and exercise only the approved opt-in timer hook in the owned model worktree."""
import ast
import os
import pathlib
from unittest.mock import Mock

from common import report,run

worktree=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-clock-sleepat')
baseline='d5bd79bec165945073f96e3518da5d995e0ae706'
assert run(['git','-C',str(worktree),'branch','--show-current'],'clock-patch-branch')=='experiment/tilexr-clock-sleepat'
assert run(['git','-C',str(worktree),'rev-parse','HEAD'],'clock-patch-base')==baseline
assert not run(['git','-C',str(worktree),'status','--porcelain'],'clock-patch-clean')
path=worktree/'PanGu/training/training.py'
source=path.read_text(encoding='utf-8')
tree=ast.parse(source)
functions={n.name:n for n in tree.body if isinstance(n,ast.FunctionDef)}
assert 'iteration' in [a.arg for a in functions['training_log'].args.args]
start=next(n for n in ast.walk(functions['pretrain']) if isinstance(n,ast.Expr) and ast.unparse(n)=='trainer.train_loop()')
elapsed=next(n for n in ast.walk(functions['training_log']) if isinstance(n,ast.Assign)
             and ast.unparse(n)=="elapsed_time = timers('interval-time').elapsed(barrier=True)")
assert not any(isinstance(n,ast.ImportFrom) and n.module=='tilexr_clock' for n in ast.walk(tree))

def verify_hooks(text):
 parsed=ast.parse(text)
 imports=[n for n in ast.walk(parsed) if isinstance(n,ast.ImportFrom) and n.module=='tilexr_clock']
 assert sorted(a.name for n in imports for a in n.names)==['close_interval_pacer','elapsed_interval']

red=False
try: verify_hooks(source)
except AssertionError: red=True
assert red
lines=source.splitlines(keepends=True)
replacements=[(start,'''try:
    trainer.train_loop()
finally:
    if os.environ.get('PANGU_TILEXR_SLEEPAT') == '1':
        from tilexr_clock import close_interval_pacer
        close_interval_pacer()
'''),(elapsed,'''if os.environ.get('PANGU_TILEXR_SLEEPAT') == '1':
    from tilexr_clock import elapsed_interval
    elapsed_time = elapsed_interval(timers('interval-time'), iteration)
else:
    elapsed_time = timers('interval-time').elapsed(barrier=True)
''')]
for node,replacement in sorted(replacements,key=lambda p:p[0].lineno,reverse=True):
 indent=' '*node.col_offset
 lines[node.lineno-1:node.end_lineno]=[indent+line+'\n' for line in replacement.splitlines()]
updated=''.join(lines)
verify_hooks(updated)
compile(updated,str(path),'exec')
parsed=ast.parse(updated)
funcs={n.name:n for n in parsed.body if isinstance(n,ast.FunctionDef)}
timer_hook=next(n for n in funcs['training_log'].body if isinstance(n,ast.If)
                and 'PANGU_TILEXR_SLEEPAT' in ast.unparse(n.test))
train_hook=next(n for n in ast.walk(funcs['pretrain']) if isinstance(n,ast.Try)
                and len(n.body)==1 and ast.unparse(n.body[0])=='trainer.train_loop()')
import sys
import types
adapter=types.ModuleType('tilexr_clock')
adapter.elapsed_interval=Mock(return_value=7.0)
adapter.close_interval_pacer=Mock()
sys.modules['tilexr_clock']=adapter
cases=[]
try:
 for enabled in (False,True):
  env={'PANGU_TILEXR_SLEEPAT':'1'} if enabled else {}
  timer=Mock()
  timer.elapsed.return_value=3.0
  namespace={'os':types.SimpleNamespace(environ=env),'timers':Mock(return_value=timer),'iteration':9}
  adapter.elapsed_interval.reset_mock()
  exec(compile(ast.Module(body=[timer_hook],type_ignores=[]),str(path),'exec'),namespace)
  if enabled:
   adapter.elapsed_interval.assert_called_once_with(timer,9)
   timer.elapsed.assert_not_called()
  else:
   timer.elapsed.assert_called_once_with(barrier=True)
   adapter.elapsed_interval.assert_not_called()
  assert namespace['elapsed_time']==(7.0 if enabled else 3.0)
  cases.append('timer-enabled' if enabled else 'timer-default')
  for failure in (False,True):
   error=RuntimeError('expected training failure')
   trainer=types.SimpleNamespace(train_loop=Mock(side_effect=error if failure else None))
   adapter.close_interval_pacer.reset_mock()
   namespace={'os':types.SimpleNamespace(environ=env),'trainer':trainer}
   try: exec(compile(ast.Module(body=[train_hook],type_ignores=[]),str(path),'exec'),namespace)
   except RuntimeError as caught: assert failure and caught is error
   else: assert not failure
   assert adapter.close_interval_pacer.call_count==int(enabled)
   cases.append(f'cleanup-enabled={enabled}-failure={failure}')
finally:
 del sys.modules['tilexr_clock']
assert max(len(line) for _,replacement in replacements for line in replacement.splitlines())<=100
path.write_text(updated,encoding='utf-8',newline='\n')
run(['git','-C',str(worktree),'diff','--check'],'clock-model-diff-check')
assert run(['git','-C',str(worktree),'diff','--name-only'],'clock-model-changed')=='PanGu/training/training.py'
run(['git','-C',str(worktree),'add','PanGu/training/training.py'],'clock-model-add')
run(['git','-C',str(worktree),'-c','user.name=Codex','-c','user.email=codex@openai.com','commit',
     '-m','Experiment with opt-in TileXR SleepAt interval pacing'],'clock-model-commit')
commit=run(['git','-C',str(worktree),'rev-parse','HEAD'],'clock-model-head')
report('clock-model-patch',{'model_branch':'experiment/tilexr-clock-sleepat','model_commit':commit,
 'baseline':baseline,'changed_files':['PanGu/training/training.py'],'syntax':'PASS','hook_cases':cases,
 'red_before_patch':red,'protected_push':False,
 'diff_stat':run(['git','-C',str(worktree),'show','--format=','--stat','HEAD'],'clock-model-stat')})
