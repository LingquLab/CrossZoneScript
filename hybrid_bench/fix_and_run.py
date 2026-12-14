"""Deploy the isolated header-guard fix, preserving original source and reference outputs."""
import argparse
import hashlib
import json
from pathlib import Path
import ssl
import sys
import tempfile
import urllib.request
import run as benchmark
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump

OLD='fa9e97627875957c17720740470b12a8804819b6'
NEW='adb5a73fc6ce75865f7ee323f9d9d022d3b81075'
ARCHIVE_SHA='08a33976756e6d6d9f7172adc7df1921dc2053bc4e8b31f6f64d9eee64e4428c'
HEADER_OLD='f9c686f03d55a5e422fc170e285ecba96855bc376540cb026cdfcea9b8214aaf'
HEADER_NEW='116fd938ada6dbcf3cecc925153bcc53b91c64ee178de3bf27631b13e1b6424d'
BINARY='75697a1e983bce8f8537ebee0ebb6f6981e1ef275fe3292350e60ca50fc06e2e'

CPU=r'''
import hashlib,json,os,pathlib,shutil,subprocess,sys,tarfile
base=pathlib.Path('/workspace/hybrid-e5b6781b-node'+str(INDEX))
old=base/('candidate-'+OLD[:7]);new=base/('candidate-'+NEW[:7]);source=new/'src'
header=pathlib.Path('deep_gemm/include/deep_gemm/mega_moe.hpp')
assert hashlib.sha256((old/'src'/header).read_bytes()).hexdigest()==HEADER_OLD,'ORIGINAL_SOURCE_CHANGED'
if not (new/'fix-ready.json').is_file():
 assert not source.exists(),'INCOMPLETE_FIX_DEPLOY_INSPECT_FIRST'
 shutil.copytree(old/'src',source,symlinks=False)
 with tarfile.open(new/'source.tgz') as archive:
  members=[]
  for m in archive:
   parts=pathlib.PurePosixPath(m.name).parts[1:]
   if not parts:continue
   assert '..' not in parts and not m.issym() and not m.islnk(),'UNSAFE_MEMBER'
   m.name='/'.join(parts);members.append(m)
  archive.extractall(source,members=members,filter='data')
 (new/'revision.txt').write_text(NEW+'\n')
 (new/'python.txt').write_text(sys.executable+'\n')
assert hashlib.sha256((source/header).read_bytes()).hexdigest()==HEADER_NEW,'FIXED_HEADER_HASH_MISMATCH'
library,=list((source/'deep_gemm').glob('_C*.so'))
assert hashlib.sha256(library.read_bytes()).hexdigest()==BINARY,'HOST_BINARY_CHANGED'
data=pathlib.Path('/dev/shm')/(RUN+'-node'+str(INDEX));data.mkdir(exist_ok=True)
gold=pathlib.Path('/dev/shm/hybrid-e5b6781b-20261214-3-node'+str(INDEX))/'golden-main'
assert len(list(gold.glob('*.pt')))==80,'MISSING_MAIN_REFERENCE'
link=data/'golden-main'
if not link.exists():link.symlink_to(gold,target_is_directory=True)
assert link.resolve()==gold.resolve(),'WRONG_REFERENCE_LINK'
probe='import deep_gemm,pathlib;assert pathlib.Path(deep_gemm.__file__).parent==pathlib.Path.cwd()/"deep_gemm"'
p=subprocess.run([sys.executable,'-B','-c',probe],cwd=source,capture_output=True,text=True,timeout=40)
assert p.returncode==0,'FIXED_PACKAGE_IMPORT_FAILED'
report={'node':INDEX,'revision':NEW,'header_sha256':HEADER_NEW,'host_binary_sha256':BINARY,'host_binary_source_revision':OLD,'source_import':True,'main_reference_files':80}
(new/'fix-ready.json').write_text(json.dumps(report))
print(json.dumps(report))
'''

JUMP=r'''
import concurrent.futures,hashlib,json,pathlib,shlex,subprocess
archive=pathlib.Path('/tmp/hybrid-e5b6781b-fixed-source.tgz')
assert hashlib.sha256(archive.read_bytes()).hexdigest()==ARCHIVE_SHA
def node(i):
 host='root@7.248.102.'+str(57+i)
 ssh=['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8',host]
 root='/workspace/hybrid-e5b6781b-node'+str(i)+'/candidate-'+NEW[:7]
 shell='set -e; mkdir -p '+root+'; cat > '+root+'/source.tgz; echo '+shlex.quote(ARCHIVE_SHA+'  '+root+'/source.tgz')+' | sha256sum -c - >/dev/null'
 try:
  with archive.open('rb') as stream:
   p=subprocess.run(ssh+[shlex.join(['docker','exec','-i','deepep_test','bash','-lc',shell])],stdin=stream,capture_output=True,timeout=35)
  assert p.returncode==0,'FIX_SOURCE_TRANSFER_FAILED'
  source='INDEX='+str(i)+'\nRUN='+repr(RUN)+'\nOLD='+repr(OLD)+'\nNEW='+repr(NEW)+'\nHEADER_OLD='+repr(HEADER_OLD)+'\nHEADER_NEW='+repr(HEADER_NEW)+'\nBINARY='+repr(BINARY)+'\n'+CPU
  command=shlex.join(['docker','exec','-i','deepep_test','bash','-lc','source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1; export PYTHONDONTWRITEBYTECODE=1; python3 -'])
  p=subprocess.run(ssh+[command],input=source,capture_output=True,text=True,timeout=75)
  if p.returncode:
   import re
   errors=[line[:300] for line in p.stderr.splitlines() if line.startswith(('AssertionError:','FileNotFoundError:','RuntimeError:'))][-2:]
   return {'node':i,'rc':p.returncode,'errors':errors}
  return json.loads(p.stdout.strip().splitlines()[-1])
 except Exception as e:return {'node':i,'error_type':type(e).__name__}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(node,range(8)))
print(json.dumps({'phase':'FIX_DEPLOY','npu_started':False,'ready':all(r.get('source_import') for r in rows),'nodes':rows},separators=(',',':')))
'''

def main():
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
    archive=Path.cwd()/'hybrid-fixed-source.tgz'
    if not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest()!=ARCHIVE_SHA:
        url='https://codeload.github.com/WUHUastronaut/DeepGEMM-Ascend-public/tar.gz/'+NEW
        with urllib.request.urlopen(url,context=ssl._create_unverified_context(),timeout=35) as stream:data=stream.read(5000001)
        assert len(data)<5000000 and hashlib.sha256(data).hexdigest()==ARCHIVE_SHA
        archive.write_bytes(data)
    with archive.open('rb') as stream:
        run_jump(args,'cat > /tmp/hybrid-e5b6781b-fixed-source.tgz',input_file=stream,timeout=30)
    code='RUN='+repr(args['run_id'])+'\nOLD='+repr(OLD)+'\nNEW='+repr(NEW)+'\nARCHIVE_SHA='+repr(ARCHIVE_SHA)+'\nHEADER_OLD='+repr(HEADER_OLD)+'\nHEADER_NEW='+repr(HEADER_NEW)+'\nBINARY='+repr(BINARY)+'\nCPU='+repr(CPU)+'\n'+JUMP
    with tempfile.TemporaryFile() as stream:
        stream.write(code.encode());stream.seek(0)
        result=json.loads(run_jump(args,'python3 -',input_file=stream,timeout=120))
    (Path.cwd()/'hybrid-fix-deploy-report.json').write_text(json.dumps(result))
    if not result['ready']:
        print(json.dumps(result,separators=(',',':')));raise SystemExit(1)
    # Only the candidate revision changes. Baseline, reference outputs, thresholds and sampling stay fixed.
    assert OLD in benchmark.JUMP and "'idle_wait_budget_seconds':3600" in benchmark.JUMP
    benchmark.JUMP=benchmark.JUMP.replace(OLD,NEW)
    benchmark.main()

if __name__=='__main__':main()
