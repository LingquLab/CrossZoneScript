"""Deploy commit-pinned sources and dependencies only to ma-2; build without NPU use."""
from pathlib import Path
import io,json,subprocess,tarfile

HERE=Path(__file__).resolve().parent
REPO=Path('D:/cross_zone/TileXR-pr252')
STAGE=Path('D:/cross_zone/pr252-b12d6fac')
HOST='ma-2'
REMOTE='/home/ma-user/work/pr252-b12d6fac/ma-2'
VERSIONS={'baseline':'73dc7a337fd60c8187bb4ed43f99b10e66c2a838','candidate':'5b333d56b6815f636fceaf8dc74f859c39040338'}
STAGE.mkdir(parents=True,exist_ok=True)

def run(args,timeout=120):
    p=subprocess.run(args,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout)
    if p.returncode:raise RuntimeError('command failed rc=%d command=%s detail=%s'%(p.returncode,args[0],p.stderr[-1200:]))
    return p.stdout

assert not run(['git','-C',str(REPO),'status','--porcelain']).strip()
# Main git archives omit gitlinks. Initialize and archive only the two build
# dependencies, at the exact revisions recorded by the candidate repository.
run(['git','-C',str(REPO),'submodule','update','--init','--depth','1','3rdparty/spdlog','3rdparty/picojson'],240)
dependencies={}
with tarfile.open(STAGE/'dependencies.tar.gz','w:gz') as output:
    for module in ('3rdparty/spdlog','3rdparty/picojson'):
        expected=run(['git','-C',str(REPO),'rev-parse','HEAD:'+module]).strip()
        assert run(['git','-C',str(REPO/module),'rev-parse','HEAD']).strip()==expected
        dependencies[module]=expected
        archive=STAGE/(Path(module).name+'.tar')
        run(['git','-C',str(REPO/module),'archive','--format=tar','--prefix='+module+'/', '--output='+str(archive),expected])
        with tarfile.open(archive) as package:
            for member in package.getmembers():
                output.addfile(member,package.extractfile(member) if member.isfile() else None)
with tarfile.open(STAGE/'dependencies.tar.gz') as package:
    assert any(m.name.startswith('3rdparty/spdlog/include/') for m in package.getmembers())
for name,revision in VERSIONS.items():
    archive=STAGE/(name+'.tar.gz')
    run(['git','-C',str(REPO),'archive','--format=tar.gz','--output='+str(archive),revision])
state=run(['ssh','-o','BatchMode=yes',HOST,'python3','-c',
    "\"from pathlib import Path;import json;root=Path('"+REMOTE+"');print(json.dumps({'targetExists':root.exists(),'buildLogs':list(p.name for p in root.glob('*build*.log')) if root.exists() else []}))\""])
(STAGE/'ma2-before-deploy.json').write_text(state,encoding='utf-8')
assert not json.loads(state)['targetExists'],'Existing task deployment requires read-only recovery before reuse'
run(['ssh','-o','BatchMode=yes',HOST,'mkdir','-p',REMOTE])
run(['scp',str(STAGE/'baseline.tar.gz'),str(STAGE/'candidate.tar.gz'),str(STAGE/'dependencies.tar.gz'),str(HERE/'build_remote.sh'),HOST+':'+REMOTE+'/'])
p=subprocess.run(['ssh','-o','BatchMode=yes',HOST,'bash',REMOTE+'/build_remote.sh'],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=1000)
(STAGE/'ma2-build.stdout').write_text(p.stdout,encoding='utf-8')
(STAGE/'ma2-build.stderr').write_text(p.stderr,encoding='utf-8')
result={'host':HOST,'deployment':REMOTE,'revisions':VERSIONS,'dependencies':dependencies,'buildExitCode':p.returncode,'summary':p.stdout[-4500:],'stderrTail':p.stderr[-1200:],'deviceTestsRun':False}
(STAGE/'ma2-build-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result))
raise SystemExit(p.returncode)
