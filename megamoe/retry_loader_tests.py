#!/usr/bin/env python3
# 功能：确认兼容补丁已部署，归档首次 loader 失败记录，再运行既定正确性和性能流程。
# 资源：保留原始证据；不重跑 HCCL，不停止其他负载，不重置设备。
import argparse,json
from pathlib import Path
from pod_ops import Operations


def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);opts=p.parse_args()
 args=json.loads(opts.args_file.read_text(encoding='utf-8-sig'));op=Operations(args)
 deployment=json.loads((op.state/'loader-compat-result.json').read_text())
 assert deployment['status']=='PASS' and deployment['deployed_hosts']==8
 assert deployment['source_patch_sha256']=='3467a6c56ff127e6f01cee2beed25dfe4b041297ae3c8b369c2c1ea342d83523'
 qualification=json.loads((op.state/'hccl-qualification-result.json').read_text())
 assert qualification['status']=='PASS' and qualification['environment_id']=='3d37d8d8f2bfb4ad5a6072d88acf094b64db63953c5845045177f76516108d78'
 marker=op.state/'loader-compat-retry-prepared.json'
 if not marker.exists():
  failed=json.loads((op.state/'full-correctness-summary.json').read_text())
  assert failed['status']=='FAIL' and failed['rank_records']==0 and failed['passed_ranks']==0
  assert failed['launch']['status']=='EXITED' and failed['launch']['exit_code']==1
  assert not (op.state/'full-performance-summary.json').exists()
  idle_probe=(Path(__file__).resolve().parent/'container_idle_probe.py').read_text()
  code='''import hashlib,json,subprocess
from pathlib import Path
work=Path(REMOTE_ROOT);runtime=work/'runtime';name='megamoe-full64-979aa1f-a2'
metadata=json.loads((runtime/'tilexr-loader-deployment.json').read_text())
assert metadata['source_patch_sha256']==PATCH_SHA and metadata['library_sha256']==LIBRARY_SHA
assert hashlib.sha256((work/'output/install/lib64/libtile-comm.so').read_bytes()).hexdigest()==LIBRARY_SHA
container=json.loads(subprocess.check_output(['docker','inspect',name],text=True,timeout=10))[0]
assert container['State']['Running'] and container['Config']['Labels']['cross-zone-session']==SESSION
probe=subprocess.run(['docker','exec',name,'python3','-c',IDLE_PROBE],capture_output=True,text=True,timeout=15)
assert probe.returncode==0,'container process probe failed'
assert json.loads(probe.stdout)['idle'],'surviving task processes; no retry'
old_marker=runtime/'full-correctness-launch.json'
if old_marker.exists():
 failed=json.loads(old_marker.read_text());assert failed['status']=='EXITED' and failed['exit_code']==1
 log=runtime/'full-correctness-launch.log';text=log.read_text(errors='replace')
 assert 'failed to load symbol RaCtxQpBind' in text and 'failed to load symbol RaCtxQpUnbind' in text
for name in ('full-correctness-launch.json','full-correctness-launch.log'):
 source=runtime/name;target=runtime/(name+'.pre-loader-compat')
 if source.exists():assert not target.exists();source.rename(target)
source=work/'output/correctness';target=work/'output/correctness.pre-loader-compat'
if source.exists():
 assert not list(source.glob('rank*_tilexr_dispatch.json')),'unexpected correctness records'
 assert not target.exists();source.rename(target)
assert not (work/'output/performance').exists(),'unexpected performance artifacts'
report=dict(ready=True,library_sha256=LIBRARY_SHA,source_patch_sha256=PATCH_SHA,old_evidence_preserved=True,hccl_repeated=False)
(runtime/'loader-compat-retry-prepared.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
'''
  for key,value in [('REMOTE_ROOT',op.remote_root),('PATCH_SHA',deployment['source_patch_sha256']),('LIBRARY_SHA',deployment['build']['library_sha256']),('SESSION',args['session_id']),('IDLE_PROBE',idle_probe)]:code=code.replace(key,repr(value))
  ready=op.call(code,timeout=35,label='loader-retry-archive-all8');assert len(ready)==8
  archive=op.state/'pre-loader-compat';archive.mkdir(exist_ok=True)
  for name in ('full-correctness-summary.json','full-correctness-ranks.json','full-correctness-result.json','finish-tests-result.json'):
   source=op.state/name;target=archive/name
   if source.exists():assert not target.exists();source.rename(target)
  marker.write_text(json.dumps(dict(source_patch_sha256=deployment['source_patch_sha256'],library_sha256=deployment['build']['library_sha256'],ready_hosts=8),indent=2))
 result=op.finish_tests()
 (op.state/'loader-compat-tests-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
 if result.get('status') in ('FAIL','BLOCKED','TIMED_OUT'):raise SystemExit(1)


if __name__=='__main__':main()
