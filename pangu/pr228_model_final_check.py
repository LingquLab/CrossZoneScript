"""Verify the final private branch and retained training evidence without rerunning training."""
import hashlib
import pathlib

from common import report,run,ssh_script

worktree=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-pr228-clock-api')
commit='77fb09598edd9cd6b426e5fedf75bdf23cd41b2b'
assert run(['git','-C',str(worktree),'rev-parse','HEAD'],'pr228-final-head')==commit
assert run(['git','-C',str(worktree),'branch','--show-current'],'pr228-final-branch')=='experiment/tilexr-pr228-clock-api'
assert not run(['git','-C',str(worktree),'status','--porcelain'],'pr228-final-clean')
assert run(['git','-C',str(worktree),'diff','--name-only',commit+'^',commit],'pr228-final-files')=='PanGu/training/training.py'
digest=hashlib.sha256((worktree/'PanGu/training/training.py').read_bytes()).hexdigest()
report('pr228-model-final',{'model_branch':'experiment/tilexr-pr228-clock-api','model_commit':commit,
 'worktree_clean':True,'protected_push':False,
 'saved_evidence':ssh_script('ma-2','remote_pr228_model_final_check.py',digest,timeout=45)})
