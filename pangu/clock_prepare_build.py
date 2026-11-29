"""Fetch public source/dependencies on Windows, transfer them, and build without server downloads."""
import pathlib
import shutil
import tarfile

from common import report,run,sha256,ssh_script

commit='47f1b856473949880f069f4931ef89dfeedfd85c'
repo=pathlib.Path('D:/cross_zone/TileXR')
worktree=pathlib.Path('D:/cross_zone/TileXR-clock-sleepat')
branch='codex/pangu-clock-sleepat'
run(['git','-C',str(repo),'fetch','origin',branch],'clock-public-fetch',timeout=180)
if not worktree.exists():
 run(['git','-C',str(repo),'worktree','add','-b',branch,str(worktree),commit],'clock-public-worktree',timeout=120)
if run(['git','-C',str(worktree),'rev-parse','HEAD'],'clock-public-head')!=commit:
 raise RuntimeError('Public experiment worktree is at an unexpected revision')
run(['git','-C',str(worktree),'submodule','update','--init','3rdparty/spdlog','3rdparty/picojson'],
    'clock-public-dependencies',timeout=300)
artifact=pathlib.Path('D:/cross_zone/artifacts')/('tilexr-clock-'+commit+'.tar.gz')
artifact.parent.mkdir(exist_ok=True)
with tarfile.open(artifact,'w:gz') as tar:
 for root,prefix in [(worktree,''),(worktree/'3rdparty/spdlog','3rdparty/spdlog'),(worktree/'3rdparty/picojson','3rdparty/picojson')]:
  names=run(['git','-C',str(root),'ls-files','-z'],'clock-archive-'+(prefix.rsplit('/',1)[-1] or 'root')).split('\0')
  for name in names:
   if not name: continue
   path=root/name
   if path.is_file() or path.is_symlink(): tar.add(path,arcname=(prefix+'/'+name).lstrip('/'),recursive=False)
remote='/home/ma-user/work/'+artifact.name
run([shutil.which('scp'),'-q','-o','BatchMode=yes',str(artifact),'ma-0:'+remote],'clock-source-upload',timeout=240)
result=ssh_script('ma-0','remote_clock_build.py',remote,sha256(artifact),commit,timeout=690)
report('clock-offline-build',result)
