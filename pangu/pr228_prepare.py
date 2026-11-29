"""Stage the public PR228 API experiment and build privately without launching device work."""
import pathlib
import shutil
import tarfile

from common import HERE,report,run,sha256,ssh_script
import npu_status

commit='deebdd77e64624c16719b6745fce90d7e8b6ba04'
repo=pathlib.Path('D:/cross_zone/TileXR')
worktree=pathlib.Path('D:/cross_zone/TileXR-pr228-clock-api')
branch='codex/pangu-pr228-clock-api'
run(['git','-C',str(repo),'fetch','origin',branch],'pr228-fetch',timeout=180)
if not worktree.exists():
 run(['git','-C',str(repo),'worktree','add','-b',branch,str(worktree),commit],'pr228-worktree')
assert run(['git','-C',str(worktree),'rev-parse','HEAD'],'pr228-head')==commit
assert not run(['git','-C',str(worktree),'status','--porcelain'],'pr228-clean')
run(['git','-C',str(worktree),'submodule','update','--init','3rdparty/spdlog','3rdparty/picojson'],
    'pr228-dependencies',timeout=300)
artifact=pathlib.Path('D:/cross_zone/artifacts')/('tilexr-pr228-'+commit+'.tar.gz')
with tarfile.open(artifact,'w:gz') as tar:
 for checkout,prefix in [(worktree,''),(worktree/'3rdparty/spdlog','3rdparty/spdlog'),
                         (worktree/'3rdparty/picojson','3rdparty/picojson')]:
  names=run(['git','-C',str(checkout),'ls-files','-z'],'pr228-files-'+(prefix.rsplit('/',1)[-1] or 'root')).split('\0')
  for name in names:
   if not name: continue
   path=checkout/name
   if path.is_file() or path.is_symlink(): tar.add(path,arcname=(prefix+'/'+name).lstrip('/'),recursive=False)
remote='/home/ma-user/work/'+artifact.name
run([shutil.which('scp'),'-q','-o','BatchMode=yes',str(artifact),'ma-2:'+remote],'pr228-upload',timeout=240)
result=ssh_script('ma-2','remote_pr228_build.py',remote,sha256(artifact),commit,timeout=690)
report('pr228-offline-build',{'build':result,'occupancy':npu_status.check_targets(npu_status.load_config(str(HERE/'env_list.json')),3),
                            'device_work_launched':False})
