"""Recover probe evidence and inspect only metadata needed for the isolated model hook."""
import ast
import pathlib

from common import run,report,ssh_script

worktree=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-clock-sleepat')
assert run(['git','-C',str(worktree),'branch','--show-current'],'clock-hook-branch')=='experiment/tilexr-clock-sleepat'
assert not run(['git','-C',str(worktree),'status','--porcelain'],'clock-hook-status')
path=worktree/'PanGu/training/training.py'
tree=ast.parse(path.read_text(encoding='utf-8'))
parents={child:node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
selected=[]
for func in tree.body:
 if not isinstance(func,(ast.FunctionDef,ast.AsyncFunctionDef)) or func.name not in ('pretrain','training_log'): continue
 for node in ast.walk(func):
  if not isinstance(node,ast.Call): continue
  text=ast.unparse(node)
  if text=="timers('interval-time').elapsed(barrier=True)" or text=='trainer.train_loop()':
   stmt=node
   while not isinstance(stmt,ast.stmt): stmt=parents[stmt]
   selected.append({'function':func.name,'line':stmt.lineno,'statement':ast.unparse(stmt),
                    'parent_kind':type(parents[stmt]).__name__,
                    'parent_test':ast.unparse(parents[stmt].test) if isinstance(parents[stmt],ast.If) else None})
imports=[ast.unparse(n) for n in tree.body if isinstance(n,(ast.Import,ast.ImportFrom)) and any(a.name=='os' for a in n.names)]
docs=[]
for p in (worktree/'docs').rglob('*.md'):
 text=p.read_text(encoding='utf-8',errors='replace')
 if any(word in text for word in ('barrier_with_L1_time','interval-time','TileXRClockSleepAt')):
  docs.append(str(p.relative_to(worktree)))
assert len(selected)==2
report('clock-model-inspect',{'probe_recheck':ssh_script('ma-0','remote_clock_probe_recheck.py',timeout=45),
       'hook_sites':selected,'os_import':imports,'matching_docs':docs[:20]})
