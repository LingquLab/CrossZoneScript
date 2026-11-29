"""Deploy the pinned private model branch and compare the same offline smoke with pacing off/on."""
import pathlib
import shutil

from common import HERE,report,run,sha256,ssh_script
import npu_status

commit='e15a8a2291d7f67bc02a260f35074b6ec3832883'
worktree=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-clock-sleepat')
assert run(['git','-C',str(worktree),'rev-parse','HEAD'],'clock-smoke-head')==commit
assert not run(['git','-C',str(worktree),'status','--porcelain'],'clock-smoke-clean')
artifact=pathlib.Path('D:/cross_zone/artifacts')/('pangu-ma-0-'+commit+'.tar')
run(['git','-C',str(worktree),'archive','--format=tar','-o',str(artifact),commit],'clock-model-archive',timeout=180)
remote='/home/ma-user/work/'+artifact.name
run([shutil.which('scp'),'-q','-o','BatchMode=yes',str(artifact),'ma-0:'+remote],'clock-model-upload',timeout=300)
deployment=ssh_script('ma-0','remote_deploy.py','ma-0',commit,sha256(artifact),remote,timeout=180)
report('clock-model-deployed',deployment)
targets=[t for t in npu_status.load_config(str(HERE/'env_list.json')) if t.name=='ma-0']
before=npu_status.check_targets(targets,1)
report('clock-model-before',before)
assert before['safe_to_use']
try:
 result=ssh_script('ma-0','remote_clock_model_smoke.py',commit,timeout=1350)
 report('clock-model-smoke',result)
finally:
 after=npu_status.check_targets(targets,1)
 report('clock-model-after',after)
assert after['safe_to_use']
