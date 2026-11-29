"""Switch the owned model hook to PR228 in a separate branch; exercise dispatch and finally cleanup."""
import ast
import pathlib
import sys
import types
from unittest.mock import Mock

from common import report,run

repo=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch')
worktree=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-pr228-clock-api')
branch='experiment/tilexr-pr228-clock-api'
baseline='e15a8a2291d7f67bc02a260f35074b6ec3832883'
assert not worktree.exists(), 'Preserve an existing experiment worktree'
run(['git','-C',str(repo),'worktree','add','-b',branch,str(worktree),baseline],'pr228-model-worktree')
path=worktree/'PanGu/training/training.py'
source=path.read_text(encoding='utf-8')
assert source.count('from tilexr_clock import ')==2
assert source.count('PANGU_TILEXR_SLEEPAT')==2
source=source.replace('from tilexr_clock import ','from tilexr_interval import ')
source=source.replace('PANGU_TILEXR_SLEEPAT','PANGU_TILEXR_TICK')
tree=ast.parse(source)
compile(source,str(path),'exec')
functions={n.name:n for n in tree.body if isinstance(n,ast.FunctionDef)}
timer_hook=next(n for n in functions['training_log'].body if isinstance(n,ast.If)
                and 'PANGU_TILEXR_TICK' in ast.unparse(n.test))
train_hook=next(n for n in ast.walk(functions['pretrain']) if isinstance(n,ast.Try)
                and len(n.body)==1 and ast.unparse(n.body[0])=='trainer.train_loop()')
adapter=types.ModuleType('tilexr_interval')
adapter.elapsed_interval=Mock(return_value=7.0)
adapter.close_interval_pacer=Mock()
sys.modules['tilexr_interval']=adapter
cases=[]
try:
 for enabled in (False,True):
  env={'PANGU_TILEXR_TICK':'1'} if enabled else {}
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
 del sys.modules['tilexr_interval']
path.write_text(source,encoding='utf-8',newline='\n')
run(['git','-C',str(worktree),'diff','--check'],'pr228-model-diff-check')
assert run(['git','-C',str(worktree),'diff','--name-only'],'pr228-model-files')=='PanGu/training/training.py'
run(['git','-C',str(worktree),'add','PanGu/training/training.py'],'pr228-model-add')
run(['git','-C',str(worktree),'-c','user.name=Codex','-c','user.email=codex@openai.com','commit',
     '-m','Try PR228 public Torch tick API at interval boundaries'],'pr228-model-commit')
commit=run(['git','-C',str(worktree),'rev-parse','HEAD'],'pr228-model-head')
report('pr228-model-patch',{'branch':branch,'commit':commit,'baseline':baseline,'hook_cases':cases,
 'syntax':'PASS','opt_in':'PANGU_TILEXR_TICK=1','protected_push':False,
 'stat':run(['git','-C',str(worktree),'show','--format=','--stat','HEAD'],'pr228-model-stat')})
