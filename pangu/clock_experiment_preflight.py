"""Create the requested model experiment branch without switching develop; inspect green prerequisites."""
import concurrent.futures
import json
import pathlib
import shutil

from common import HERE, REPO, report, run, ssh_script
import npu_status

baseline='d5bd79bec165945073f96e3518da5d995e0ae706'
branch='experiment/tilexr-clock-sleepat'
worktree=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-clock-sleepat')
assert run(['git','-C',str(REPO),'rev-parse','HEAD'],'clock-model-baseline')==baseline
if not worktree.exists():
 run(['git','-C',str(REPO),'worktree','add','-b',branch,str(worktree),baseline],'clock-model-worktree',timeout=120)
assert run(['git','-C',str(worktree),'branch','--show-current'],'clock-model-branch')==branch
assert run(['git','-C',str(worktree),'status','--porcelain'],'clock-model-status')==''
guidance=worktree/'AGENTS.md'
tilexr=pathlib.Path('D:/cross_zone/TileXR')
url='https://github.com/LingquLab/TileXR.git'
if not tilexr.exists():
 run(['git','clone','--config','core.longpaths=true',url,str(tilexr)],'clock-tilexr-clone',timeout=240)
assert run(['git','-C',str(tilexr),'remote','get-url','origin'],'clock-tilexr-origin')==url
occupancy=npu_status.check_targets(npu_status.load_config(str(HERE/'env_list.json')),3)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 futures={alias:pool.submit(ssh_script,alias,'remote_clock_preflight.py',timeout=90) for alias in ['ma-0','ma-2']}
 servers={alias:future.result() for alias,future in futures.items()}
report('clock-experiment-preflight',{'model_branch':branch,'model_worktree':str(worktree),'model_baseline':baseline,
       'model_guidance':guidance.read_text(encoding='utf-8')[:10000] if guidance.is_file() else None,
       'tilexr_checkout':str(tilexr),'tilexr_head':run(['git','-C',str(tilexr),'rev-parse','HEAD'],'clock-tilexr-head'),
       'occupancy':occupancy,'servers':servers})
