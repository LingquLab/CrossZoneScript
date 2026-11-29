"""Deploy the pinned private model branch and compare the same offline smoke with pacing off/on."""
import pathlib
import shutil

from common import HERE,report,run,sha256,ssh_script
import npu_status

commit='da39297137e81be147aa340584c98da7bb66b9d3'
worktree=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-pr228-profile')
assert run(['git','-C',str(worktree),'rev-parse','HEAD'],'pr228-capture-head')==commit
assert not run(['git','-C',str(worktree),'status','--porcelain'],'pr228-capture-clean')
artifact=pathlib.Path('D:/cross_zone/artifacts')/('pangu-ma-2-'+commit+'.tar')
run(['git','-C',str(worktree),'archive','--format=tar','-o',str(artifact),commit],'pr228-profile-archive',timeout=180)
remote='/home/ma-user/work/'+artifact.name
run([shutil.which('scp'),'-q','-o','BatchMode=yes',str(artifact),'ma-2:'+remote],'pr228-profile-upload',timeout=300)
deployment=ssh_script('ma-2','remote_deploy.py','ma-2',commit,sha256(artifact),remote,timeout=180)
report('pr228-profile-deployed',deployment)
targets=[t for t in npu_status.load_config(str(HERE/'env_list.json')) if t.name=='ma-2']
before=npu_status.check_targets(targets,1)
report('pr228-profile-before',before)
assert before['safe_to_use']
try:
 result=ssh_script('ma-2','remote_pr228_profile_capture.py',commit,timeout=1650)
 report('pr228-profile-smoke',result)
finally:
 after=npu_status.check_targets(targets,1)
 report('pr228-profile-after',after)
assert after['safe_to_use']
