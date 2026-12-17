"""固定拉取最新稀疏布局提交，在pod3新目录构建一次Host扩展并校验分发。"""
import argparse
import json
from pathlib import Path,PurePosixPath
import shlex
import subprocess as sp
import sys
import tarfile

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent/'pod2_32')]
import tilexr1216_ep16 as driver
from preload_build import base,OPTS,download
from sparse_contract1217 import PIN,RECIPE,SNAPSHOT,LIBRARY,sha

RECIPE=PurePosixPath(RECIPE.as_posix())
SNAPSHOT=PurePosixPath(SNAPSHOT.as_posix())

OUTPUT=Path('D:/1-code/261209_mega/profiling/1217_pod3_sparse_abba_ep16')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path)
    args=parser.parse_args();params=json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert params in ({},{'phase':'build'})
    OUTPUT.mkdir(parents=True,exist_ok=True);driver.OUTPUT=OUTPUT
    assert not (OUTPUT/'build-complete.json').exists(),'SPARSE_BUILD_ALREADY_COMPLETED'
    archive,receipt=OUTPUT/'prepare/candidate.tar',OUTPUT/'prepare/candidate-source.json'
    reused=archive.is_file() and receipt.is_file()
    if reused:
        saved=json.loads(receipt.read_text(encoding='utf-8'))
        assert saved['revision']==PIN and saved['download_zone']=='green' and sha(archive)==saved['archive_sha256'],'CACHED_SPARSE_SOURCE_MISMATCH'
    else:
        assert not archive.exists() and not receipt.exists(),'PARTIAL_SOURCE_DOWNLOAD_REQUIRES_INSPECTION'
        archive,receipt=download(pin=PIN,branch='codex/megamoe-combine-sentinel-nosync-token-major',output=OUTPUT/'prepare')
    print(json.dumps(dict(stage='SPARSE_PIN_FETCHED',revision=PIN,archive_sha256=sha(archive),
        download_host='github.com',certificate_verification='download-local Git http.sslVerify=false through existing proxy',
        download_reused=reused,new_npu_tests=0)),flush=True)
    bundle=OUTPUT/'prepare/source-bundle.tar'
    names=('sparse_contract1217.py','sparse_node_build1217.py','pushonly_patch1217.py','candidate.tar','candidate-source.json')
    with tarfile.open(bundle,'w') as output:
        for name in names[:2]:output.add(HERE/name,arcname=name)
        output.add(HERE.parent/'pod2_32/pushonly_patch1217.py',arcname='pushonly_patch1217.py')
        output.add(archive,arcname='candidate.tar');output.add(receipt,arcname='candidate-source.json')
    extract='import hashlib,pathlib,sys,tarfile\nrecipe=pathlib.Path('+repr(str(RECIPE))+')\nallowed='+repr(names)+'\n'
    extract+='''payload={}
with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as archive:
 for member in archive:
  assert member.isfile() and member.name in allowed and member.name not in payload
  payload[member.name]=archive.extractfile(member).read()
assert set(payload)==set(allowed)
recipe.mkdir(parents=True,exist_ok=True)
# 只将内容与本批次完全一致的错误路径文件移入/home/cyj，保留作审计，不删除文件。
malformed=pathlib.Path(str(pathlib.PureWindowsPath(str(recipe))))
if malformed!=recipe and malformed.exists():
 assert malformed.is_dir() and not malformed.is_symlink()
 assert {path.name for path in malformed.iterdir()}==set(payload),'UNEXPECTED_MALFORMED_RECIPE_CONTENTS'
 assert all((malformed/name).is_file() and not (malformed/name).is_symlink() and (malformed/name).read_bytes()==data for name,data in payload.items())
 quarantine=recipe/'windows-path-source-files'
 assert not quarantine.exists()
 malformed.rename(quarantine)
malformed_bundle=pathlib.Path(str(pathlib.PureWindowsPath(str(recipe/'source-bundle.tar'))))
if malformed_bundle!=recipe/'source-bundle.tar' and malformed_bundle.exists():
 assert malformed_bundle.is_file() and not malformed_bundle.is_symlink()
 with tarfile.open(malformed_bundle) as archive:
  members=archive.getmembers()
  assert len(members)==len(payload) and {member.name for member in members}==set(payload)
  assert all(member.isfile() and archive.extractfile(member).read()==payload[member.name] for member in members)
 quarantine=recipe/'windows-path-source-bundle.tar'
 assert not quarantine.exists()
 malformed_bundle.rename(quarantine)
for name,data in payload.items():
  path=recipe/name
  if path.exists() and path.read_bytes()!=data:
   assert name=='sparse_node_build1217.py' and not path.is_symlink()
   assert hashlib.sha256(path.read_bytes().replace(bytes((13,10)),bytes((10,)))).hexdigest()=='307d82456594bb04c7034fae83040a00344a46f2cbacb826c34053bd4ba09791','UNEXPECTED_PREVIOUS_BUILDER'
   previous=recipe/'sparse_node_build1217.before-eol-normalization.py'
   assert not previous.exists()
   path.rename(previous)
  path.write_bytes(data)
'''
    with bundle.open('rb') as stream:
        received=sp.run([*base(),'python3 -c '+shlex.quote(extract)],stdin=stream,capture_output=True,timeout=150)
    assert received.returncode==0,'SPARSE_BASTION_SOURCE_TRANSFER_FAILED'
    store='import hashlib,io,pathlib,sys,tarfile\np=pathlib.Path('+repr(str(RECIPE/'source-bundle.tar'))+')\n'
    store+='data=sys.stdin.buffer.read()\nassert hashlib.sha256(data).hexdigest()=='+repr(sha(bundle))+'\n'
    store+='''def members(data):
 with tarfile.open(fileobj=io.BytesIO(data)) as archive:
  entries=archive.getmembers()
  assert len(entries)==5 and all(entry.isfile() for entry in entries)
  result={entry.name:archive.extractfile(entry).read() for entry in entries}
  assert len(result)==5
  return result
if p.exists() and p.read_bytes()!=data:
 assert not p.is_symlink()
 previous=members(p.read_bytes());current=members(data)
 assert set(previous)==set(current)
 changed={name for name in current if previous[name]!=current[name]}
 if changed:
  assert changed=={'sparse_node_build1217.py'},'UNEXPECTED_SOURCE_BUNDLE_CHANGE'
  assert hashlib.sha256(previous['sparse_node_build1217.py'].replace(bytes((13,10)),bytes((10,)))).hexdigest()=='307d82456594bb04c7034fae83040a00344a46f2cbacb826c34053bd4ba09791'
  backup=p.with_name('source-bundle-before-eol-normalization.tar')
  assert not backup.exists()
  p.rename(backup)
p.write_bytes(data)
'''
    with bundle.open('rb') as stream:
        received=sp.run([*base(),'python3 -c '+shlex.quote(store)],stdin=stream,capture_output=True,timeout=150)
    assert received.returncode==0,'SPARSE_RELAY_BUNDLE_TRANSFER_FAILED'
    program='import concurrent.futures as cf,hashlib,json,pathlib,shlex,subprocess as sp\n'
    program+='opts='+repr(OPTS)+'\nrecipe=pathlib.Path('+repr(str(RECIPE))+')\nextract='+repr(extract)+'\n'
    program+='snapshot=pathlib.Path('+repr(str(SNAPSHOT))+')\nlibrary='+repr(LIBRARY)+'\n'
    program+='''def rows(text):return [json.loads(line) for line in text.splitlines() if line.startswith('{')]
def one(node):
 command='python3 -c '+shlex.quote(extract)+' && '+shlex.join(['python3',str(recipe/'sparse_node_build1217.py'),'--node',str(node),'--prepare'])
 with (recipe/'source-bundle.tar').open('rb') as stream:
  r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],stdin=stream,capture_output=True,text=True,timeout=150)
 (recipe/('source-resume-eol-node'+str(node)+'.log')).write_text(r.stdout+'\\n'+r.stderr)
 evidence=rows(r.stdout)
 assert r.returncode==0 and len(evidence)==1,'SPARSE_NODE_PREPARATION_FAILED'
 return dict(node=node,**evidence[0]) if 'node' not in evidence[0] else evidence[0]
with cf.ThreadPoolExecutor(max_workers=2) as pool:prepared=list(pool.map(one,[58,59]))
print(json.dumps(dict(stage='SPARSE_TWO_NODE_SOURCE_READY',nodes=prepared,new_npu_tests=0)),flush=True)
command=shlex.join(['python3',str(recipe/'sparse_node_build1217.py'),'--node','58','--build'])
r=sp.run(['ssh',*opts,'root@7.248.102.58',command],stdin=sp.DEVNULL,capture_output=True,text=True,timeout=940)
(recipe/'host-build-node58.log').write_text(r.stdout+'\\n'+r.stderr)
evidence=rows(r.stdout)
assert r.returncode==0 and len(evidence)==1 and evidence[0]['stage']=='SPARSE_HOST_EXTENSION_READY','SPARSE_HOST_BUILD_FAILED'
built=evidence[0];digest=built['extension_sha256'];target=recipe/'host-extension.so'
if target.exists():
 with target.open('rb') as stream:assert hashlib.file_digest(stream,'sha256').hexdigest()==digest
else:
 with target.open('xb') as stream:
  transfer=sp.run(['ssh',*opts,'root@7.248.102.58','cat '+shlex.quote(str(snapshot/library))],stdin=sp.DEVNULL,stdout=stream,stderr=sp.PIPE,timeout=120)
 assert transfer.returncode==0
 with target.open('rb') as stream:assert hashlib.file_digest(stream,'sha256').hexdigest()==digest
install='import hashlib,pathlib,sys\\np=pathlib.Path('+repr(str(snapshot/library))+')\\ndata=sys.stdin.buffer.read()\\nassert hashlib.sha256(data).hexdigest()=='+repr(digest)+'\\nassert not p.exists() or p.read_bytes()==data\\np.write_bytes(data)\\n'
command='python3 -c '+shlex.quote(install)+' && '+shlex.join(['python3',str(recipe/'sparse_node_build1217.py'),'--node','59','--install-sha',digest])
with target.open('rb') as stream:r=sp.run(['ssh',*opts,'root@7.248.102.59',command],stdin=stream,capture_output=True,text=True,timeout=150)
(recipe/'host-install-node59.log').write_text(r.stdout+'\\n'+r.stderr)
evidence=rows(r.stdout)
assert r.returncode==0 and len(evidence)==1 and evidence[0]['extension_sha256']==digest,'SPARSE_EXTENSION_DISTRIBUTION_FAILED'
result=dict(stage='SPARSE_HOST_BUILD_COMPLETE',revision=built['revision'],nodes=[58,59],extension_sha256=digest,
 extension_bytes=built['extension_bytes'],host_extension_rebuilt=True,new_npu_tests=0,import_probe_run=False)
(recipe/'host-build-complete.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result),flush=True)
'''
    code,results=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,timeout=1300,label='source-host-build')
    assert code==0 and len(results)==2 and results[-1]['stage']=='SPARSE_HOST_BUILD_COMPLETE'
    (OUTPUT/'build-complete.json').write_text(json.dumps(results[-1],indent=2),encoding='utf-8')
    return 0


if __name__=='__main__':raise SystemExit(main())
