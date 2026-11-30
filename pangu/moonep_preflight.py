"""Create the requested independent public clone and inspect the three named environments."""
import concurrent.futures
import pathlib
import shutil

from common import ALIASES,report,run,ssh_script

repo=pathlib.Path('D:/cross_zone/TileXR-moonep-validation')
url='https://github.com/LingquLab/TileXR.git'
commit='24db130f6d8e22595d6a71eb0455e1943e793be0'
if not repo.exists():
 run(['git','clone','--no-checkout','--config','core.longpaths=true',url,str(repo)],'moonep-clone',timeout=240)
 run(['git','-C',str(repo),'checkout','--detach',commit],'moonep-checkout')
assert run(['git','-C',str(repo),'remote','get-url','origin'],'moonep-origin')==url
assert run(['git','-C',str(repo),'rev-parse','HEAD'],'moonep-head')==commit
assert not run(['git','-C',str(repo),'status','--porcelain'],'moonep-clean')
effective={}
for alias in ALIASES:
 settings=run([shutil.which('ssh'),'-G',alias],'moonep-ssh-effective-'+alias)
 values=dict(line.split(' ',1) for line in settings.splitlines() if ' ' in line)
 effective[alias]={key:values.get(key) for key in ('hostname','user','port')}
def inspect(alias):
 try: return {'alias':alias,'ssh':effective[alias],'environment':ssh_script(alias,'remote_moonep_preflight.py',timeout=100)}
 except Exception as error: return {'alias':alias,'ssh':effective[alias],'status':'inspection_failed','error':str(error)[:300]}
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
 environments=list(pool.map(inspect,ALIASES))
report('moonep-preflight',{'clone':str(repo),'origin':url,'source_commit':commit,
 'worktree_clean':True,'environments':environments,'device_work_launched':False})
