import concurrent.futures,hashlib,json,os,shlex,shutil,subprocess
from pathlib import Path
REV='bf7613129092225bb1c8fdd264b46621e502b9ce'
EXT='b96a535560bf447eb7022bd345af75fe285848b0a737101e84f2d4387c2ea20b'
REMOTE='/home/codex-megamoe-ep64-bf76131-bs256-20261215'
OLD='/home/codex-megamoe-ep64-843-20261214'
ROOT=Path.cwd()/'inline512-build';assert ROOT.is_dir()
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
SSH=str(native) if native.is_file() else shutil.which('ssh')
def argv(alias,cmd):return [SSH,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=15',alias,cmd]
def call(alias,code,label,timeout=180,stdin=None):
 code='\n'.join(k+'='+repr(v) for k,v in dict(REV=REV,EXT=EXT,REMOTE=REMOTE,OLD=OLD).items())+'\n'+code
 p=subprocess.run(argv(alias,'docker exec '+('-i ' if stdin else '')+'deepep_test python3 -c '+shlex.quote(code)),stdin=stdin,capture_output=True,timeout=timeout)
 (ROOT/(label+'.stdout')).write_bytes(p.stdout);(ROOT/(label+'.stderr')).write_bytes(p.stderr)
 assert p.returncode==0,'Failed '+label+'; logs retained'
 return json.loads([x for x in p.stdout.decode().splitlines() if x.startswith('{')][-1])
PACKAGE=r'''
import hashlib,io,json,tarfile
from pathlib import Path
r=Path(REMOTE);result=json.loads((r/'build-result.json').read_text());assert result['revision']==REV
ext=list((r/'source/deep_gemm').glob('_C*.so'));assert len(ext)==1
assert hashlib.sha256(ext[0].read_bytes()).hexdigest()==EXT
archive=r/'runtime-inline512.tar.gz';assert not archive.exists()
files={}
with tarfile.open(archive,'w:gz',format=tarfile.GNU_FORMAT) as out:
 def add(name,body):
  info=tarfile.TarInfo(name);info.size=len(body);info.mode=0o644;out.addfile(info,io.BytesIO(body));files[name]=hashlib.sha256(body).hexdigest()
 with tarfile.open(r/'source.tar.gz') as src:
  for m in src:
   assert m.isfile();add('source/'+m.name,src.extractfile(m).read())
 add('source/deep_gemm/'+ext[0].name,ext[0].read_bytes())
 for name in ('libstdc++.so.6','libgcc_s.so.1'):add('compiler-runtime/'+name,(Path(OLD)/'runtime/compiler-runtime'/name).read_bytes())
 body=json.dumps(dict(revision=REV,extension_sha256=EXT,headers=result['headers'],files=files)).encode()
 info=tarfile.TarInfo('manifest.json');info.size=len(body);out.addfile(info,io.BytesIO(body))
print(json.dumps(dict(path=str(archive),bytes=archive.stat().st_size,sha256=hashlib.sha256(archive.read_bytes()).hexdigest())))
'''
DEPLOY=r'''
import hashlib,json,os,subprocess,sys,tarfile
from pathlib import Path
r=Path(REMOTE);r.mkdir(exist_ok=True);runtime=r/'runtime'
assert not runtime.exists(),'Deployment exists, inspect state'
a=r/'runtime-incoming.tar.gz';assert not a.exists()
a.write_bytes(sys.stdin.buffer.read());assert a.stat().st_size==SIZE and hashlib.sha256(a.read_bytes()).hexdigest()==SHA
runtime.mkdir()
with tarfile.open(a) as t:
 for m in t:
  p=Path(m.name);assert m.isfile() and not p.is_absolute() and '..' not in p.parts
  dst=runtime/p;dst.parent.mkdir(parents=True,exist_ok=True);dst.write_bytes(t.extractfile(m).read());dst.chmod(m.mode&0o777)
manifest=json.loads((runtime/'manifest.json').read_text());assert manifest['revision']==REV and manifest['extension_sha256']==EXT
for name,sha in manifest['files'].items():assert hashlib.sha256((runtime/name).read_bytes()).hexdigest()==sha,name
headers={p.relative_to(runtime/'source').as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in (runtime/'source/deep_gemm/include').rglob('*.hpp')};assert headers==manifest['headers']
sdk='/usr/local/Ascend/cann-9.3.0'
env=dict(os.environ,ASCEND_HOME_PATH=sdk,ASCEND_TOOLKIT_HOME=sdk,PYTHONPATH=str(runtime/'source'),PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1',LD_LIBRARY_PATH=str(runtime/'compiler-runtime')+':'+sdk+'/lib64:'+os.environ.get('LD_LIBRARY_PATH',''))
code="import json,hashlib;from pathlib import Path;import torch,torch_npu,deep_gemm as dg;print(json.dumps(dict(extension_sha256=hashlib.sha256(Path(dg._C.__file__).read_bytes()).hexdigest(),torch=torch.__version__,torch_npu=torch_npu.__version__)))"
p=subprocess.run(['/usr/local/python3.12.13/bin/python3','-c',code],cwd=runtime/'source',env=env,capture_output=True,text=True,timeout=60)
(r/'import.stdout').write_text(p.stdout);(r/'import.stderr').write_text(p.stderr);assert p.returncode==0,'Import failed'
imported=json.loads([x for x in p.stdout.splitlines() if x.startswith('{')][-1]);assert imported['extension_sha256']==EXT
result=dict(status='PASS',revision=REV,header_count=len(headers),archive_sha256=SHA,**imported)
(r/'runtime-ready.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''
package=call('ep64-57',PACKAGE,'package')
a=ROOT/'runtime-inline512.tar.gz'
with a.open('wb') as out,(ROOT/'download.stderr').open('wb') as err:
 p=subprocess.run(argv('ep64-57','docker exec deepep_test cat '+package['path']),stdout=out,stderr=err,timeout=240)
assert p.returncode==0 and a.stat().st_size==package['bytes'] and hashlib.sha256(a.read_bytes()).hexdigest()==package['sha256']
def one(n):
 with a.open('rb') as stream:
  result=call('ep64-'+str(n),'SHA='+repr(package['sha256'])+'\nSIZE='+str(package['bytes'])+'\n'+DEPLOY,'deploy-'+str(n),300,stream)
 return dict(alias='ep64-'+str(n),**result)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool: rows=list(pool.map(one,range(57,65)))
(ROOT/'deployment.json').write_text(json.dumps(rows,indent=2));print(json.dumps(dict(status='PASS',hosts=rows,npu_workload_started=False)))
