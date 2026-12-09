#!/usr/bin/env python3
# 功能：将已构建的容量适配库和 wheel 部署到任务目录，并在无 NPU 的容器中验证导入。
# 资源：保留旧库与 Python 包；仅在任务容器没有工作进程时切换，不重跑 HCCL。
import argparse,base64,hashlib,json
from pathlib import Path
from pod_ops import Operations


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8-sig'))
    op=Operations(args);here=Path(__file__).resolve().parent
    built=json.loads((op.state/'capacity-source-build-result.json').read_text());assert built['status']=='PASS' and built['source_hosts']==8
    body=(op.state/'capacity-runtime.tar.gz').read_bytes();assert hashlib.sha256(body).hexdigest()==built['bundle_sha256']
    probe=(here/'container_idle_probe.py').read_text()
    cpu='''import ctypes,hashlib,json,pathlib,subprocess,sys
work=pathlib.Path('/work');target=work/'output/python-capacity';wheel=next((work/'output/capacity-artifacts').glob('*.whl'))
assert not target.exists(),'install target already exists; inspect prior effects'
r=subprocess.run([sys.executable,'-m','pip','install','--no-index','--no-deps','--target',str(target),str(wheel)],capture_output=True,text=True,timeout=60)
(work/'runtime/capacity-install.log').write_text(r.stdout+'\\n'+r.stderr);assert r.returncode==0,'wheel installation failed'
sys.path.insert(0,str(target))
import torch,torch_npu,deep_gemm
extension=next((target/'deep_gemm').glob('_C*.so'))
library=work/'output/capacity-artifacts/libtile-comm.so';handle=ctypes.CDLL(str(library))
assert getattr(handle,'TileXRCommInitRankWithSharedQpDomainSize')
assert getattr(handle,'TileXRGetUDMARegistryHost')
assert str(target) in deep_gemm.__file__
print(json.dumps(dict(import_exit=0,sized_domain_api=True,registry_api=True,extension_sha256=hashlib.sha256(extension.read_bytes()).hexdigest(),library_sha256=hashlib.sha256(library.read_bytes()).hexdigest())))
'''
    code='''import hashlib,io,json,os,subprocess,sys,tarfile
from pathlib import Path
work=Path(REMOTE_ROOT);runtime=work/'runtime';name='megamoe-full64-979aa1f-a2'
container=json.loads(subprocess.check_output(['docker','inspect',name],text=True,timeout=10))[0]
assert container['State']['Running'] and container['Config']['Labels']['cross-zone-session']==SESSION
r=subprocess.run(['docker','exec',name,'python3','-c',IDLE_PROBE],capture_output=True,text=True,timeout=15)
assert r.returncode==0 and json.loads(r.stdout)['idle'],'task still has work processes; no deployment'
body=sys.stdin.buffer.read(64000000);assert hashlib.sha256(body).hexdigest()==BUILD['bundle_sha256']
source=json.loads((runtime/'workspace-capacity-source.json').read_text())
assert {k:v['patch_sha256'] for k,v in source['repositories'].items()}==BUILD['source_patches']
for repo,record in source['repositories'].items():
 for relative,item in record['files'].items():assert hashlib.sha256((work/repo/relative).read_bytes()).hexdigest()==item['after_sha256']
destination=work/'output/capacity-artifacts';destination.mkdir(exist_ok=True)
with tarfile.open(fileobj=io.BytesIO(body),mode='r:gz') as archive:
 assert set(archive.getnames())==set(BUILD['artifacts'])
 for item in archive:
  assert item.isfile() and len(Path(item.name).parts)==1
  content=archive.extractfile(item).read();assert hashlib.sha256(content).hexdigest()==BUILD['artifacts'][item.name]['sha256']
  (destination/item.name).write_bytes(content)
command=['docker','run','--rm','--name','megamoe-capacity-import','--runtime=runc','--network=none','-e','ASCEND_VISIBLE_DEVICES=void','-v',str(work)+':/work','-v','/usr/local/Ascend/driver:/usr/local/Ascend/driver:ro','-v','/usr/local/mpich-4.1.3:/usr/local/mpich-4.1.3:ro',IMAGE,'/work/runtime/runtime_env.sh','python3','-c',CPU_PROBE]
r=subprocess.run(command,capture_output=True,text=True,timeout=100)
(runtime/'capacity-import.log').write_text(r.stdout+'\\n'+r.stderr)
assert r.returncode==0,'CPU import probe failed; inspect capacity-import.log'
probe=next(json.loads(line) for line in r.stdout.splitlines() if line.startswith('{'))
assert probe['library_sha256']==BUILD['artifacts']['libtile-comm.so']['sha256']
previous=work/'output/python-pre-capacity';assert not previous.exists()
library=work/'output/install/lib64/libtile-comm.so';backup=library.with_name('libtile-comm.pre-capacity.so')
assert hashlib.sha256(library.read_bytes()).hexdigest()=='45eb6b037b8382ac7c7a7694156f3ae248939ed7df6cd51cc0900f8eb5c7fd6a'
assert not backup.exists()
os.replace(work/'output/python',previous);os.replace(work/'output/python-capacity',work/'output/python')
backup.write_bytes(library.read_bytes())
temporary=library.with_name('libtile-comm.capacity.tmp');temporary.write_bytes((destination/'libtile-comm.so').read_bytes());temporary.chmod(library.stat().st_mode);os.replace(temporary,library)
subprocess.run(['docker','restart','--time','5',name],capture_output=True,check=True,timeout=30)
report=dict(status='PASS',task_container_lifetime_refreshed=True,source_patches=BUILD['source_patches'],library_sha256=probe['library_sha256'],extension_sha256=probe['extension_sha256'],cpu_probe=probe,npu_workload_started=False)
(runtime/'workspace-capacity-deployment.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
'''
    replacements=[('REMOTE_ROOT',op.remote_root),('SESSION',args['session_id']),('IDLE_PROBE',probe),('BUILD',built),('IMAGE',op.image),('CPU_PROBE',cpu)]
    for key,value in replacements:code=code.replace(key,repr(value))
    compile(code,'capacity-deploy','exec')
    # 大脚本经 stdin 发送；二进制包另经内嵌 base64 解码，避免 Windows cmd 长度限制。
    encoded=base64.b64encode(body).decode()
    code=code.replace("body=sys.stdin.buffer.read(64000000)","body=__import__('base64').b64decode("+repr(encoded)+")")
    rows=op.call(code,timeout=140,label='capacity-deploy-all8');assert len(rows)==8
    assert len({row['extension_sha256'] for row in rows})==1 and len({row['library_sha256'] for row in rows})==1
    result=dict(status='PASS',stage='capacity-deployed',hosts=8,source_patches=built['source_patches'],library_sha256=rows[0]['library_sha256'],extension_sha256=rows[0]['extension_sha256'],npu_workload_started=False,hccl_repeated=False)
    (op.state/'capacity-deployment-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))


if __name__=='__main__':main()
