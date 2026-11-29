"""Fetch and archive the pinned experiment, build separately and validate on ma-0."""
from pathlib import Path
import subprocess,json,shlex
here=Path(__file__).resolve().parent;repo=Path('D:/cross_zone/TileXR-pr252');stage=Path('D:/cross_zone/pr252-b12d6fac')
root='/home/ma-user/work/pr252-b12d6fac/ma-0';revision='e3c10684250afc8e53fc4ec235b200ed83e7dabe'
def run(argv,timeout=120):
    p=subprocess.run(argv,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout)
    if p.returncode:raise RuntimeError('command failed: '+argv[0]+' rc='+str(p.returncode))
    return p.stdout
assert run(['git','-C',str(repo),'remote','get-url','origin']).strip().removesuffix('.git')=='https://github.com/LingquLab/TileXR'
assert not run(['git','-C',str(repo),'status','--porcelain']).strip()
run(['git','-C',str(repo),'fetch','origin',revision],240)
run(['git','-C',str(repo),'archive','--format=tar.gz','--output='+str(stage/'pipeline-overlap.tar.gz'),revision])
run(['scp',str(stage/'pipeline-overlap.tar.gz')]+[str(here/f) for f in ['build_overlap_remote.sh','overlap_regression_remote.py','dispatch_remote.py']]+['ma-0:'+root+'/'],90)
command='bash '+root+'/build_overlap_remote.sh && source /usr/local/Ascend/ascend-toolkit/set_env.sh && python3 '+root+'/overlap_regression_remote.py'
p=subprocess.run(['ssh','-o','BatchMode=yes','ma-0','bash -c '+shlex.quote(command)],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=4200)
(stage/'overlap-deploy-r1.stdout').write_text(p.stdout,encoding='utf-8');(stage/'overlap-deploy-r1.stderr').write_text(p.stderr,encoding='utf-8')
print(json.dumps({'host':'ma-0','revision':revision,'exitCode':p.returncode,'summary':p.stdout[-18000:],'errorTail':p.stderr[-700:]}));raise SystemExit(p.returncode)
