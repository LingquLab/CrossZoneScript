"""Deploy commit-pinned archives from the green clone and build on idle-target ma-0."""
from pathlib import Path
import hashlib,json,subprocess,tarfile

HERE=Path(__file__).resolve().parent
REPO=Path('D:/cross_zone/TileXR-pr252')
STAGE=Path('D:/cross_zone/pr252-b12d6fac')
REMOTE='/home/ma-user/work/pr252-b12d6fac/ma-0'
VERSIONS={'baseline':'73dc7a337fd60c8187bb4ed43f99b10e66c2a838','candidate':'5b333d56b6815f636fceaf8dc74f859c39040338'}
STAGE.mkdir(parents=True,exist_ok=True)

def run(args,timeout=120):
    p=subprocess.run(args,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout)
    if p.returncode:raise RuntimeError('command failed rc=%d command=%s detail=%s'%(p.returncode,args[0],p.stderr[-1200:]))
    return p.stdout

assert not run(['git','-C',str(REPO),'status','--porcelain']).strip()
for name,revision in VERSIONS.items():
    archive=STAGE/(name+'.tar.gz')
    run(['git','-C',str(REPO),'archive','--format=tar.gz','--output='+str(archive),revision])
    # This fixture does not consume submodules; bundled 3rdparty headers must exist.
    with tarfile.open(archive) as package:
        assert any(m.name.startswith('3rdparty/spdlog/include/') for m in package.getmembers())
run(['ssh','-o','BatchMode=yes','ma-0','mkdir','-p',REMOTE])
run(['scp',str(STAGE/'baseline.tar.gz'),str(STAGE/'candidate.tar.gz'),str(HERE/'build_remote.sh'),'ma-0:'+REMOTE+'/'])
p=subprocess.run(['ssh','-o','BatchMode=yes','ma-0','bash',REMOTE+'/build_remote.sh'],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=1000)
(STAGE/'remote-build.stdout').write_text(p.stdout,encoding='utf-8')
(STAGE/'remote-build.stderr').write_text(p.stderr,encoding='utf-8')
print(json.dumps({'host':'ma-0','deployment':REMOTE,'revisions':VERSIONS,'buildExitCode':p.returncode,'summary':p.stdout[-4500:],'stderrTail':p.stderr[-1200:],'deviceTestsRun':False}))
raise SystemExit(p.returncode)
