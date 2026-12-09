#!/usr/bin/env python3
# 功能：将蓝区 RM loader diff 应用到绿区独立 worktree，重编译并分发 Host 库。
# 资源：仅修改本任务 checkout 和部署目录；日志、原库及失败测试记录保留在绿区。
import argparse,base64,hashlib,json,os,subprocess
from pathlib import Path
from pod_ops import Operations


def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);opts=p.parse_args()
 args=json.loads(opts.args_file.read_text(encoding='utf-8-sig'));op=Operations(args)
 here=Path(__file__).resolve().parent
 manifest=json.loads((here/'tilexr-rm-loader.json').read_text())
 patch=here/'tilexr-rm-loader.patch'
 assert hashlib.sha256(patch.read_bytes()).hexdigest()==manifest['patch_sha256']
 original=op.workspace/'TileXR-pr-268'; candidate=op.workspace/'TileXR-pr-268-compat-loader'
 def git(*argv,cwd=original):
  return subprocess.check_output(['git',*argv],cwd=cwd,stderr=subprocess.STDOUT,timeout=40).decode().strip()
 assert git('rev-parse','HEAD')==manifest['base_revision']
 if not candidate.exists():git('worktree','add','--detach',str(candidate),manifest['base_revision'])
 assert git('rev-parse','HEAD',cwd=candidate)==manifest['base_revision']
 if git('diff','--quiet',cwd=candidate)!='':raise AssertionError('unexpected git output')
 subprocess.run(['git','apply','--check','--ignore-space-change',str(patch)],cwd=candidate,check=True,capture_output=True,timeout=20)
 subprocess.run(['git','apply','--ignore-space-change',str(patch)],cwd=candidate,check=True,capture_output=True,timeout=20)
 for name,row in manifest['files'].items():
  assert hashlib.sha256((candidate/name).read_bytes().replace(b'\r\n',b'\n')).hexdigest()==row['after_sha256']
 (op.state/'tilexr-loader-patch.json').write_text(json.dumps({k:v for k,v in manifest.items() if k!='files'},indent=2))
 code='''import base64,hashlib,json
from pathlib import Path
work=Path(REMOTE_ROOT);repo=work/'TileXR-pr-268';manifest=MANIFEST
for name,row in manifest['files'].items():
 target=repo/name;body=target.read_bytes().replace(b'\\r\\n',b'\\n')
 assert hashlib.sha256(body).hexdigest() in (row['before_sha256'],row['after_sha256']),name
for name,row in manifest['files'].items():
 body=base64.b64decode(row['body']);assert hashlib.sha256(body).hexdigest()==row['after_sha256']
 (repo/name).write_bytes(body)
provenance={k:v for k,v in manifest.items() if k!='files'}
(work/'runtime/tilexr-source-patch.json').write_text(json.dumps(provenance,indent=2))
print(json.dumps(dict(source_patch_sha256=manifest['patch_sha256'],updated_files=len(manifest['files']),npu_workload_started=False)))
'''.replace('REMOTE_ROOT',repr(op.remote_root)).replace('MANIFEST',repr(manifest))
 applied=op.call(code,timeout=25,label='loader-patch-applied-all8');assert len(applied)==8
 probe='''#include "udma/tilexr_hccp_loader.h"
int main() { TileXR::TileXRHccpLoader loader; if(loader.Load()!=0 || !loader.Loaded()) return 1; loader.Unload(); return loader.Loaded() || loader.RaCtxQpCreate; }
'''
 shell='''set -e
source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
cmake --build /work/output/tilexr-build --target tile-comm -j 4
g++ -std=c++17 -DTILEXR_LOG_DISABLE_SPDLOG -I/work/TileXR-pr-268/src/comm /work/runtime/loader_probe.cpp /work/TileXR-pr-268/src/comm/udma/tilexr_hccp_loader.cpp -ldl -pthread -o /work/runtime/loader_probe
/work/runtime/loader_probe
'''
 code='''import base64,hashlib,json,subprocess
from pathlib import Path
work=Path(REMOTE_ROOT);runtime=work/'runtime'
(runtime/'loader_probe.cpp').write_text(PROBE)
name='megamoe-rm-loader-build'
command=['docker','run','--rm','--name',name,'--runtime=runc','--network=none','-e','ASCEND_VISIBLE_DEVICES=void','-v',str(work)+':/work','-v','/usr/local/Ascend/driver:/usr/local/Ascend/driver:ro',IMAGE,'bash','-c',SHELL]
with (runtime/'loader-rebuild.log').open('w') as log:r=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=240)
assert r.returncode==0,'CPU rebuild or real-library loader probe failed; inspect loader-rebuild.log'
candidates=list((work/'output/tilexr-build').rglob('libtile-comm.so'));assert len(candidates)==1
body=candidates[0].read_bytes()
report=dict(rebuild_exit=0,real_library_loader_probe_exit=0,library_sha256=hashlib.sha256(body).hexdigest(),library_bytes=len(body),npu_workload_started=False)
(runtime/'loader-rebuild.json').write_text(json.dumps(report,indent=2))
print(json.dumps(dict(report,payload=base64.b64encode(body).decode())))
'''
 for key,value in [('REMOTE_ROOT',op.remote_root),('PROBE',probe),('IMAGE',op.image),('SHELL',shell)]:code=code.replace(key,repr(value))
 built=op.call(code,cluster='builder',timeout=270,label='loader-rebuild-builder');assert len(built)==1
 build=built[0];body=base64.b64decode(build.pop('payload'));assert hashlib.sha256(body).hexdigest()==build['library_sha256']
 assert build['library_sha256']!='b7b1ba0fb841b975c7548d15df0c1238bc62b5665886912e6ed08df3ebde1df5'
 (op.state/'libtile-comm-rm-loader.so').write_bytes(body)
 code='''import hashlib,json,os,subprocess,sys
from pathlib import Path
work=Path(REMOTE_ROOT);name='megamoe-full64-979aa1f-a2'
inspect=subprocess.run(['docker','inspect',name],capture_output=True,text=True,timeout=10);assert inspect.returncode==0
container=json.loads(inspect.stdout)[0];assert container['Config']['Labels']['cross-zone-session']==SESSION
assert container['Config']['Labels']['purpose']=='megamoe-full64'
top=subprocess.run(['docker','top',name,'-eo','comm'],capture_output=True,text=True,timeout=10);assert top.returncode==0
commands=top.stdout.splitlines()[1:];assert commands and all(s.strip()=='sleep' for s in commands),'task container has surviving processes; stop deployment'
body=sys.stdin.buffer.read(10000000);assert hashlib.sha256(body).hexdigest()==LIBRARY_SHA
path=work/'output/install/lib64/libtile-comm.so';old=path.read_bytes();old_sha=hashlib.sha256(old).hexdigest()
assert old_sha in ('b7b1ba0fb841b975c7548d15df0c1238bc62b5665886912e6ed08df3ebde1df5',LIBRARY_SHA)
backup=path.with_name('libtile-comm.pre-loader-compat.so')
if old_sha!=LIBRARY_SHA:
 if backup.exists():assert backup.read_bytes()==old
 else:backup.write_bytes(old)
 temporary=path.with_name('libtile-comm.loader-compat.tmp');temporary.write_bytes(body);temporary.chmod(path.stat().st_mode);os.replace(temporary,path)
report=dict(library_sha256=LIBRARY_SHA,source_patch_sha256=PATCH_SHA,base_revision=BASE,library_bytes=len(body),npu_workload_started=False)
(work/'runtime/tilexr-loader-deployment.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report))
'''
 for key,value in [('REMOTE_ROOT',op.remote_root),('SESSION',args['session_id']),('LIBRARY_SHA',build['library_sha256']),('PATCH_SHA',manifest['patch_sha256']),('BASE',manifest['base_revision'])]:code=code.replace(key,repr(value))
 deployed=op.call(code,payload=body,timeout=40,label='loader-library-deployed-all8');assert len(deployed)==8
 result=dict(status='PASS',stage='loader-compat-deployed',windows_candidate=str(candidate),source_patch_sha256=manifest['patch_sha256'],build=build,deployed_hosts=len(deployed),hccl_repeated=False,npu_workload_started=False)
 (op.state/'loader-compat-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))


if __name__=='__main__':main()
