#!/usr/bin/env python3
# 功能：同步蓝区容量修复 diff，执行 Host 库和 wheel 的 CPU 构建，保留产物供独立部署。
# 资源：使用任务目录和独立 Windows worktree；不更换设备映射，不启动 NPU 测试。
import argparse,base64,hashlib,io,json,shutil,subprocess,tarfile
from pathlib import Path
from pod_ops import Operations


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8-sig'))
    op=Operations(args);here=Path(__file__).resolve().parent
    body=(here/'workspace-capacity-source.tar.gz').read_bytes();archive_sha=hashlib.sha256(body).hexdigest()
    assert archive_sha=='9a101de705c9bc1482fe84215799321a863dbd23d837739921e2cd064152ca94'
    manifest=json.loads((here/'workspace-capacity-manifest.json').read_text())
    with tarfile.open(fileobj=io.BytesIO(body),mode='r:gz') as archive:
        for name,repo in manifest['repositories'].items():
            original=op.workspace/name;candidate=op.workspace/(name+'-capacity')
            head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=original,text=True,timeout=15).strip()
            assert head==repo['base_revision']
            assert not candidate.exists(),'candidate exists; inspect prior effects before reuse'
            subprocess.run(['git','worktree','add','--detach',str(candidate),head],cwd=original,check=True,capture_output=True,timeout=40)
            patch=archive.extractfile(repo['patch_file']).read();assert hashlib.sha256(patch).hexdigest()==repo['patch_sha256']
            patch_path=op.state/repo['patch_file'];patch_path.write_bytes(patch)
            subprocess.run(['git','apply','--check','--ignore-space-change',str(patch_path)],cwd=candidate,check=True,capture_output=True,timeout=15)
            subprocess.run(['git','apply','--ignore-space-change',str(patch_path)],cwd=candidate,check=True,capture_output=True,timeout=15)
            for relative,row in repo['files'].items():
                assert hashlib.sha256((candidate/relative).read_bytes().replace(b'\r\n',b'\n')).hexdigest()==row['after_sha256']
    probe=(here/'container_idle_probe.py').read_text()
    code='''import hashlib,io,json,subprocess,sys,tarfile
from pathlib import Path
work=Path(REMOTE_ROOT);name='megamoe-full64-979aa1f-a2'
container=json.loads(subprocess.check_output(['docker','inspect',name],text=True,timeout=10))[0]
assert container['State']['Running'] and container['Config']['Labels']['cross-zone-session']==SESSION
r=subprocess.run(['docker','exec',name,'python3','-c',PROBE],capture_output=True,text=True,timeout=15)
assert r.returncode==0 and json.loads(r.stdout)['idle'],'surviving task processes; no source update'
body=sys.stdin.buffer.read(2000000);assert hashlib.sha256(body).hexdigest()==ARCHIVE_SHA
with tarfile.open(fileobj=io.BytesIO(body),mode='r:gz') as archive:
 manifest=json.load(archive.extractfile('manifest.json'));updates=[]
 for name,repo in manifest['repositories'].items():
  for relative,row in repo['files'].items():
   path=Path(relative);assert not path.is_absolute() and '..' not in path.parts
   target=work/name/path;before=hashlib.sha256(target.read_bytes().replace(b'\\r\\n',b'\\n')).hexdigest() if target.exists() else None
   assert before in row['before_sha256']+[row['after_sha256']],str(path)
   content=archive.extractfile('source/'+name+'/'+relative).read();assert hashlib.sha256(content).hexdigest()==row['after_sha256']
   updates.append((target,content))
 for target,content in updates:target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(content)
(work/'runtime/workspace-capacity-source.json').write_text(json.dumps(manifest,indent=2))
print(json.dumps(dict(updated_files=len(updates),source_archive_sha256=ARCHIVE_SHA,npu_workload_started=False)))
'''
    for key,value in [('REMOTE_ROOT',op.remote_root),('SESSION',args['session_id']),('PROBE',probe),('ARCHIVE_SHA',archive_sha)]:code=code.replace(key,repr(value))
    compile(code,'remote-source','exec');assert len(base64.b64encode(code.encode()))<7000
    updated=op.call(code,payload=body,timeout=45,label='capacity-source-all8');assert len(updated)==8
    shell='''set -e
source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
export LD_LIBRARY_PATH=/work/output/compiler-runtime:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64/driver:${LD_LIBRARY_PATH}
cmake --build /work/output/tilexr-build --target tile-comm -j 4
bash /work/build-support/build.sh /work wheel
'''
    code='''import base64,hashlib,io,json,shutil,subprocess,tarfile
from pathlib import Path
work=Path(REMOTE_ROOT);runtime=work/'runtime'
backup=work/'output/pre-capacity-build';backup.mkdir(exist_ok=True)
for path in (work/'output/wheels').glob('*.whl'):
 target=backup/path.name
 if not target.exists():shutil.copyfile(path,target)
command=['docker','run','--rm','--name','megamoe-capacity-build','--runtime=runc','--network=none','-e','ASCEND_VISIBLE_DEVICES=void','-v',str(work)+':/work','-v','/usr/local/Ascend/driver:/usr/local/Ascend/driver:ro',IMAGE,'bash','-c',SHELL]
with (runtime/'capacity-build.log').open('w') as log:r=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=360)
assert r.returncode==0,'CPU build failed; inspect capacity-build.log'
libraries=list((work/'output/tilexr-build').rglob('libtile-comm.so'));wheels=list((work/'output/wheels').glob('*.whl'))
assert len(libraries)==1 and len(wheels)==1
buffer=io.BytesIO();artifacts={}
with tarfile.open(fileobj=buffer,mode='w:gz') as archive:
 for path,target in [(libraries[0],'libtile-comm.so'),(wheels[0],wheels[0].name)]:
  archive.add(path,arcname=target,recursive=False);artifacts[target]=dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(),bytes=path.stat().st_size)
body=buffer.getvalue();report=dict(status='PASS',stage='capacity-cpu-build',artifacts=artifacts,bundle_sha256=hashlib.sha256(body).hexdigest(),bundle_bytes=len(body),npu_workload_started=False)
(runtime/'capacity-build.json').write_text(json.dumps(report,indent=2))
print(json.dumps(dict(report,payload=base64.b64encode(body).decode())))
'''
    for key,value in [('REMOTE_ROOT',op.remote_root),('IMAGE',op.image),('SHELL',shell)]:code=code.replace(key,repr(value))
    built=op.call(code,cluster='builder',timeout=390,label='capacity-cpu-build');assert len(built)==1
    report=built[0];payload=base64.b64decode(report.pop('payload'));assert hashlib.sha256(payload).hexdigest()==report['bundle_sha256']
    (op.state/'capacity-runtime.tar.gz').write_bytes(payload)
    report.update(source_archive_sha256=archive_sha,source_patches={name:row['patch_sha256'] for name,row in manifest['repositories'].items()},source_hosts=8,hccl_repeated=False)
    (op.state/'capacity-source-build-result.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))


if __name__=='__main__':main()
