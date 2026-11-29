"""Verify the final private branch and retained training evidence without rerunning training."""
import hashlib
import pathlib

from common import report,run,ssh_script

worktree=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-clock-sleepat')
commit='e15a8a2291d7f67bc02a260f35074b6ec3832883'
assert run(['git','-C',str(worktree),'rev-parse','HEAD'],'clock-final-head')==commit
assert run(['git','-C',str(worktree),'branch','--show-current'],'clock-final-branch')=='experiment/tilexr-clock-sleepat'
assert not run(['git','-C',str(worktree),'status','--porcelain'],'clock-final-clean')
assert run(['git','-C',str(worktree),'diff','--name-only',commit+'^',commit],'clock-final-files')=='PanGu/training/training.py'
digest=hashlib.sha256((worktree/'PanGu/training/training.py').read_bytes()).hexdigest()
report('clock-model-final',{'model_branch':'experiment/tilexr-clock-sleepat','model_commit':commit,
 'worktree_clean':True,'protected_push':False,
 'saved_evidence':ssh_script('ma-0','remote_clock_model_final_check.py',digest,timeout=45)})
