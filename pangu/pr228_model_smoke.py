"""Deploy the pinned private model branch and compare the same offline smoke with pacing off/on."""
import pathlib
import shutil

from common import HERE,report,run,sha256,ssh_script
import npu_status

commit='77fb09598edd9cd6b426e5fedf75bdf23cd41b2b'
worktree=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-pr228-clock-api')
assert run(['git','-C',str(worktree),'rev-parse','HEAD'],'pr228-smoke-head')==commit
assert not run(['git','-C',str(worktree),'status','--porcelain'],'pr228-smoke-clean')
artifact=pathlib.Path('D:/cross_zone/artifacts')/('pangu-ma-2-'+commit+'.tar')
run(['git','-C',str(worktree),'archive','--format=tar','-o',str(artifact),commit],'pr228-model-archive',timeout=180)
remote='/home/ma-user/work/'+artifact.name
run([shutil.which('scp'),'-q','-o','BatchMode=yes',str(artifact),'ma-2:'+remote],'pr228-model-upload',timeout=300)
deployment=ssh_script('ma-2','remote_deploy.py','ma-2',commit,sha256(artifact),remote,timeout=180)
report('pr228-model-deployed',deployment)
targets=[t for t in npu_status.load_config(str(HERE/'env_list.json')) if t.name=='ma-2']
before=npu_status.check_targets(targets,1)
report('pr228-model-before',before)
assert before['safe_to_use']
try:
 result=ssh_script('ma-2','remote_pr228_model_smoke.py',commit,timeout=1350)
 report('pr228-model-smoke',result)
finally:
 after=npu_status.check_targets(targets,1)
 report('pr228-model-after',after)
assert after['safe_to_use']
