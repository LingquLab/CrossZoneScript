"""Enable all world ranks in the isolated capture callback after observed CLI rank filtering."""
import ast
import pathlib

from common import report,run

worktree=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-pr228-profile')
assert run(['git','-C',str(worktree),'rev-parse','HEAD'],'profile-ranks-base')=='5b04cb65ec5b4b600f26527cd9b2f29b68855f99'
assert not run(['git','-C',str(worktree),'status','--porcelain'],'profile-ranks-clean')
path=worktree/'PanGu/training/callback/common_plugin/perf_profiling_callback.py'
text=path.read_text(encoding='utf-8')
old='self.profile_ranks = config.profiler_config.profile_ranks'
assert text.count(old)==1
updated=text.replace(old,'self.profile_ranks = list(range(torch.distributed.get_world_size()))')
compile(updated,str(path),'exec')
tree=ast.parse(updated)
assert any(isinstance(n,ast.Assign) and ast.unparse(n)=='self.profile_ranks = list(range(torch.distributed.get_world_size()))' for n in ast.walk(tree))
path.write_text(updated,encoding='utf-8',newline='\n')
run(['git','-C',str(worktree),'diff','--check'],'profile-ranks-diff')
run(['git','-C',str(worktree),'add',str(path.relative_to(worktree))],'profile-ranks-add')
run(['git','-C',str(worktree),'-c','user.name=Codex','-c','user.email=codex@openai.com','commit',
     '-m','Collect every world rank in the isolated profiling experiment'],'profile-ranks-commit')
report('pr228-profile-all-ranks',{'commit':run(['git','-C',str(worktree),'rev-parse','HEAD'],'profile-ranks-head'),
 'branch':'experiment/tilexr-pr228-profile','all_world_ranks':True,'syntax':'PASS','protected_push':False})
