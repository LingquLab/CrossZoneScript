"""Package the independent clone on green Windows and build a private MoonEP install on ma-2."""
import pathlib
import shutil
import tarfile

from common import report,run,sha256,ssh_script

commit='24db130f6d8e22595d6a71eb0455e1943e793be0'
repo=pathlib.Path('D:/cross_zone/TileXR-moonep-validation')
assert run(['git','-C',str(repo),'rev-parse','HEAD'],'moonep-build-head')==commit
assert not run(['git','-C',str(repo),'status','--porcelain'],'moonep-build-clean')
run(['git','-C',str(repo),'submodule','update','--init','3rdparty/spdlog','3rdparty/picojson'],
    'moonep-build-dependencies',timeout=300)
archive=pathlib.Path('D:/cross_zone/artifacts')/('tilexr-moonep-'+commit+'.tar.gz')
with tarfile.open(archive,'w:gz') as tar:
 for checkout,prefix in [(repo,''),(repo/'3rdparty/spdlog','3rdparty/spdlog'),(repo/'3rdparty/picojson','3rdparty/picojson')]:
  names=run(['git','-C',str(checkout),'ls-files','-z'],'moonep-archive-'+(prefix.rsplit('/',1)[-1] or 'root')).split('\0')
  for name in names:
   if not name: continue
   path=checkout/name
   if path.is_file() or path.is_symlink(): tar.add(path,arcname=(prefix+'/'+name).lstrip('/'),recursive=False)
remote='/home/ma-user/work/'+archive.name
run([shutil.which('scp'),'-q','-o','BatchMode=yes',str(archive),'ma-2:'+remote],'moonep-build-upload',timeout=300)
report('moonep-private-build',ssh_script('ma-2','remote_moonep_build.py',remote,sha256(archive),commit,timeout=1050))
