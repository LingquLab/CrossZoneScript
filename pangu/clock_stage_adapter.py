"""Stage a Python-only public revision while retaining the verified native build provenance."""
import pathlib
import shutil

from common import run,sha256

NATIVE_COMMIT='47f1b856473949880f069f4931ef89dfeedfd85c'
ADAPTER_COMMIT='de974a0a8a8fe972bd097d7a768d870384113113'

def stage_adapter():
 worktree=pathlib.Path('D:/cross_zone/TileXR-clock-sleepat')
 run(['git','-C',str(worktree),'fetch','origin','codex/pangu-clock-sleepat'],'clock-adapter-fetch',timeout=180)
 if run(['git','-C',str(worktree),'status','--porcelain'],'clock-adapter-status'):
  raise RuntimeError('Public adapter worktree has local changes; preserved')
 run(['git','-C',str(worktree),'merge','--ff-only',ADAPTER_COMMIT],'clock-adapter-update',timeout=60)
 changed=run(['git','-C',str(worktree),'diff','--name-only',NATIVE_COMMIT,ADAPTER_COMMIT,'--','src','include','cmake','CMakeLists.txt'],
             'clock-adapter-native-check')
 if changed: raise RuntimeError('Native source changed; an adapter-only update cannot reuse the native build')
 artifact=pathlib.Path('D:/cross_zone/artifacts')/('tilexr-clock-adapter-'+ADAPTER_COMMIT+'.tar')
 run(['git','-C',str(worktree),'archive','--format=tar','-o',str(artifact),ADAPTER_COMMIT,
      'integrations/straggler_torch','tests/diagnostics/integration/test_clock_pacer.py'],'clock-adapter-archive')
 remote='/home/ma-user/work/'+artifact.name
 run([shutil.which('scp'),'-q','-o','BatchMode=yes',str(artifact),'ma-0:'+remote],'clock-adapter-upload',timeout=120)
 return remote,sha256(artifact),ADAPTER_COMMIT
