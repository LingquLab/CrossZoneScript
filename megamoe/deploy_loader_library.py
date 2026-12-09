#!/usr/bin/env python3
# 功能：仅继续未完成的 Host 库分发，复用已验证的编译产物，不重复源码应用或编译。
# 资源：检查任务容器内进程后原子替换本任务库；保留原库与部署记录，不启动 NPU。
import argparse, base64, hashlib, json
from pathlib import Path
from pod_ops import Operations


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8-sig'))
    op=Operations(args);here=Path(__file__).resolve().parent
    manifest=json.loads((here/'tilexr-rm-loader.json').read_text())
    body=(op.state/'libtile-comm-rm-loader.so').read_bytes()
    library_sha=hashlib.sha256(body).hexdigest()
    assert library_sha=='45eb6b037b8382ac7c7a7694156f3ae248939ed7df6cd51cc0900f8eb5c7fd6a'
    manifest=dict(manifest, files={path: {'after_sha256': row['after_sha256']}
                                   for path, row in manifest['files'].items()})
    probe=(here/'container_idle_probe.py').read_text()
    code='''import hashlib,json,os,subprocess,sys
from pathlib import Path
work=Path(REMOTE_ROOT);name='megamoe-full64-979aa1f-a2';manifest=MANIFEST
container=json.loads(subprocess.check_output(['docker','inspect',name],text=True,timeout=10))[0]
assert container['State']['Running'] and container['Config']['Labels']['cross-zone-session']==SESSION
assert container['Config']['Labels']['purpose']=='megamoe-full64'
r=subprocess.run(['docker','exec',name,'python3','-c',IDLE_PROBE],capture_output=True,text=True,timeout=15)
assert r.returncode==0,'container process probe failed'
processes=json.loads(r.stdout);assert processes['idle'],'surviving task processes; no library replacement'
for relative,row in manifest['files'].items():
 assert hashlib.sha256((work/'TileXR-pr-268'/relative).read_bytes()).hexdigest()==row['after_sha256']
body=sys.stdin.buffer.read(10000000);assert hashlib.sha256(body).hexdigest()==LIBRARY_SHA
path=work/'output/install/lib64/libtile-comm.so';old=path.read_bytes();old_sha=hashlib.sha256(old).hexdigest()
assert old_sha in ('b7b1ba0fb841b975c7548d15df0c1238bc62b5665886912e6ed08df3ebde1df5',LIBRARY_SHA)
backup=path.with_name('libtile-comm.pre-loader-compat.so')
if old_sha!=LIBRARY_SHA:
 if backup.exists():assert backup.read_bytes()==old
 else:backup.write_bytes(old)
 temporary=path.with_name('libtile-comm.loader-compat.tmp');temporary.write_bytes(body);temporary.chmod(path.stat().st_mode);os.replace(temporary,path)
report=dict(library_sha256=LIBRARY_SHA,source_patch_sha256=manifest['patch_sha256'],base_revision=manifest['base_revision'],library_bytes=len(body),npu_workload_started=False,process_probe=processes)
(work/'runtime/tilexr-loader-deployment.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
'''
    for key,value in [('REMOTE_ROOT',op.remote_root),('MANIFEST',manifest),('SESSION',args['session_id']),('IDLE_PROBE',probe),('LIBRARY_SHA',library_sha)]:
        code=code.replace(key,repr(value))
    compile(code,'remote-deploy','exec')
    assert len(base64.b64encode(code.encode())) < 7000, 'Windows cmd command length budget exceeded'
    rows=op.call(code,payload=body,timeout=45,label='loader-library-deployed-proc-all8')
    assert len(rows)==8 and all(row['library_sha256']==library_sha for row in rows)
    result=dict(status='PASS',stage='loader-compat-deployed',source_patch_sha256=manifest['patch_sha256'],
                build=dict(rebuild_exit=0,real_library_loader_probe_exit=0,library_sha256=library_sha,library_bytes=len(body),reused=True),
                deployed_hosts=8,hccl_repeated=False,npu_workload_started=False)
    (op.state/'loader-compat-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))


if __name__=='__main__':main()
