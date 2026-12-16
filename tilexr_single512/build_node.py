"""Build the single-512-byte Host and kernel together, retaining the established MEM runtime."""
import base64,hashlib,io,json,os,shutil,subprocess,sys,tarfile
from pathlib import Path
payload=json.loads(sys.stdin.read())
original=Path('/dev/shm/tilexr-independent-mem-4abdd6b8-v1')
base=json.loads((original/'prepare.json').read_text())
assert base['status']=='PREPARED' and base['revision']=='f97c02867c450c66318ab9046a62079ff6f4c113'
for name,digest in payload['base_sha256'].items():assert hashlib.sha256((original/'install'/name).read_bytes()).hexdigest()==digest
root=Path('/dev/shm/tilexr-single512-4abdd6b8-v1');root.mkdir(exist_ok=False)
shutil.copytree(original/'install',root/'install');(root/'source').mkdir();(root/'tmp').mkdir()
blob=base64.b64decode(payload['archive'])
with tarfile.open(fileobj=io.BytesIO(blob),mode='r:gz') as archive:archive.extractall(root/'source',filter='data')
(root/'source-revision.txt').write_text(payload['revision'])
command='''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
cmake -S source/tests/memory/peer_send -B probe -DTILEXR_PREFIX="$PWD/install" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PWD/install" -DCMAKE_INSTALL_LIBDIR=lib
cmake --build probe -j8
cmake --install probe
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
if [ -x "$toolchain-g++" ]; then
 stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
 export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
fi
export LD_LIBRARY_PATH="$PWD/install/lib:$LD_LIBRARY_PATH"
ldd install/bin/tilexr_peer_send_host > ldd.txt
! grep 'not found' ldd.txt
'''
with (root/'build.log').open('x') as log:
 p=subprocess.run(['bash','-c',command],cwd=root,env=dict(os.environ,TMPDIR=str(root/'tmp')),stdout=log,stderr=subprocess.STDOUT,timeout=150)
r=dict(revision=payload['revision'],runtime_revision=base['revision'],root=str(root),status='PREPARED' if p.returncode==0 else 'BUILD_FAILED',build_exit=p.returncode,npu_started=False,sdk=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()),source_archive_sha256=hashlib.sha256(blob).hexdigest())
r['sha256']={str(q.relative_to(root/'install')):hashlib.sha256(q.read_bytes()).hexdigest() for q in (root/'install').rglob('*') if q.is_file() and (q.suffix in ('.so','.o','.json') or q.name=='tilexr_peer_send_host')}
assert r['sha256']['lib/libtile-comm.so']==payload['base_sha256']['lib/libtile-comm.so'],'MEM runtime changed'
if p.returncode:r['errors']=[line[:300] for line in (root/'build.log').read_text(errors='replace').splitlines() if any(w in line.lower() for w in ['error:','failed','not found'])][-8:]
(root/'prepare.json').write_text(json.dumps(r,indent=2));print(json.dumps(r))
if p.returncode:raise SystemExit(1)
