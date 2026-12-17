"""Migrate the approved runtime/code to all eight pod3 nodes via the bastion."""
import json
from pathlib import Path
import shlex
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pod2_32'))
import tilexr1216_ep16 as driver
from preload_build import OPTS

OUTPUT=Path('D:/1-code/261209_mega/profiling/1217_pod3_pushonly_abba_ep16')


def main():
    OUTPUT.mkdir(parents=True,exist_ok=True);driver.OUTPUT=OUTPUT
    files={name:Path(__file__).with_name(name).read_text() for name in ('bundle1217.py','install1217.py')}
    program='import concurrent.futures as cf,hashlib,json,pathlib,shlex,subprocess as sp\n'
    program+='files='+repr(files)+'\nopts='+repr(OPTS)+'\n'
    program+='''root=pathlib.Path('/home/cyj/combine32-compare')
report=root/'pod3-migration1217';report.mkdir(exist_ok=True)
inventory=json.loads((root/'pod3-migration1217-inventory.json').read_text())
assert not inventory['active_pod2_controllers']
assert len(inventory['nodes'])==12 and all(row['exit_code']==0 for row in inventory['nodes'])
command='python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')
r=sp.run(['ssh',*opts,'root@7.248.102.65',command],input=files['bundle1217.py'],capture_output=True,text=True,timeout=150)
(report/'source-build.log').write_text(r.stdout+'\\n'+r.stderr)
rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
assert r.returncode==0 and len(rows)==1,'SOURCE_BUNDLE_FAILED'
source=rows[0];assert source['stage']=='POD3_SOURCE_BUNDLE_READY'
print(json.dumps(source,separators=(',',':')),flush=True)
archive=report/'verified-abba-source.tar.gz'
if not archive.exists():
 temporary=archive.with_suffix('.gz.part');assert not temporary.exists()
 with temporary.open('xb') as target:
  r=sp.run(['ssh',*opts,'root@7.248.102.65','cat '+shlex.quote(source['archive'])],stdin=sp.DEVNULL,
   stdout=target,stderr=sp.PIPE,timeout=150)
 assert r.returncode==0
 temporary.rename(archive)
with archive.open('rb') as stream:assert hashlib.file_digest(stream,'sha256').hexdigest()==source['sha256']
assert archive.stat().st_size==source['bytes']
def one(node):
 helper='/home/cyj/.pod3-abba-install1217.py'
 deploy='import pathlib,sys;p=pathlib.Path('+repr(helper)+');p.parent.mkdir(exist_ok=True);s=sys.stdin.read();assert not p.exists() or p.read_text()==s;p.write_text(s)'
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote(deploy)],
  input=files['install1217.py'],capture_output=True,text=True,timeout=40)
 assert r.returncode==0,'NODE_INSTALLER_DEPLOY_FAILED_'+str(node)
 cmd='python3 '+helper+' --node '+str(node)+' --sha256 '+source['sha256']
 with archive.open('rb') as stream:
  r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),cmd],stdin=stream,capture_output=True,text=True,timeout=240)
 (report/('node'+str(node)+'-migration.log')).write_text(r.stdout+'\\n'+r.stderr)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 return dict(node=node,exit_code=r.returncode,evidence=rows[-1:] if len(rows)==1 else [])
with cf.ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(one,range(57,65)))
receipt=dict(stage='POD3_EIGHT_NODE_MIGRATION',nodes=results,new_npu_tests=0,processes_stopped=0)
(report/'complete.json').write_text(json.dumps(receipt,indent=2))
print(json.dumps(receipt,separators=(',',':')),flush=True)
assert all(row['exit_code']==0 and len(row['evidence'])==1 and row['evidence'][0]['stage']=='POD3_NODE_MIGRATION_COMPLETE'
 for row in results),'POD3_MIGRATION_INCOMPLETE'
'''
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),
                          source=program,timeout=850,label='migration-run')
    (OUTPUT/'migration-receipt.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    assert code==0 and len(rows)==2,'POD3_CODE_RUNTIME_MIGRATION_FAILED'
    return 0


if __name__=='__main__':raise SystemExit(main())
