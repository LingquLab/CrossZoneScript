"""Rebuild missing BS32 interleave variants offline, preserving the pinned source and native extension."""
import base64
import hashlib
import json
from pathlib import Path
import runtime_files
import retry_20261215 as retry
from prepare import WORK,jump

BUILD='/home/hzy/test-runs/pr43-m128-cache-repair-20261215'

def files():
 result={name:(Path(__file__).parent.parent/'podc_dataflag_compare'/name).read_text() for name in ['native_key.py','cache_tools.py']}
 generator=runtime_files.runtime_bundle.bundle.files()['offline_cache.py']
 before="task,cann=Path(task),Path(cann);snapshot=task/'snapshot';cache=task/'jit'"
 assert generator.count(before)==1
 generator=generator.replace(before,"task,cann=Path(task),Path(cann);snapshot=Path("+repr(retry.cfg.ARTIFACT_ROOT+'/m128/snapshot')+");cache=task/'jit'")
 before="0,'false',str(bool(dispatch)).lower()"
 assert generator.count(before)==1
 generator=generator.replace(before,"0,str(bs<=32).lower(),str(bool(dispatch)).lower()")
 # This repair always targets m128; its scratch directory name is unrelated to the branch.
 assert generator.count("task.name=='m128'")==2
 generator=generator.replace("task.name=='m128'",'True')
 generator=generator.replace('dict(bs=bs,block_m=bm','dict(interleave_nz=bs<=32,low_latency=True,bs=bs,block_m=bm')
 result['offline_cache.py']=generator
 return result

BUILD_SOURCE=r'''import hashlib,json,pathlib,re,shutil,tarfile,time
from offline_cache import prepare
from cache_tools import compiler_info
build=pathlib.Path(BUILD_ROOT);original=pathlib.Path(ARTIFACT_ROOT)/'m128';cann=pathlib.Path('/usr/local/Ascend/cann-9.3.0.P257')
build.mkdir(parents=True,exist_ok=True);old=json.loads((original/'jit/prepared.json').read_text())
assert old['world']==64 and old['batch_sizes']==[32,64,128] and len(old['entries'])==8
assert compiler_info(cann)==old['compiler_info']
source=(original/'snapshot/csrc/jit_kernels/mega_moe.hpp').read_text()
assert 'const bool interleave_nz = is_low_latency and args.num_tokens <= 32;' in source
cache=build/'jit';cache.mkdir(exist_ok=True);(cache/'cache').mkdir(exist_ok=True)
for entry in old['entries']:
 target=cache/'cache'/entry['entry']
 if not target.exists():shutil.copytree(original/'jit/cache'/entry['entry'],target)
began=time.monotonic();ready=prepare(build,cann)
assert ready['snapshot']==str(original/'snapshot') and ready['extension_sha256']==old['extension_sha256']
old_keys={e['entry'] for e in old['entries']};new_keys={e['entry'] for e in ready['entries']}
assert len(new_keys-old_keys)==2 and old_keys-new_keys=={e['entry'] for e in old['entries'] if e.get('bs')==32}
assert all(e['interleave_nz']==(e['bs']<=32) for e in ready['entries'] if 'bs' in e)
requested=original/'jit/tmp/907367-8daa63b7-2836d0c8-af5968a9/kernel.asc'
actual_match=None
if requested.is_file():
 entry=next(e for e in ready['entries'] if e.get('bs')==32 and e.get('combine_urma'))
 actual_match=requested.read_bytes()==(cache/'cache'/entry['entry']/'kernel.asc').read_bytes()
 assert actual_match,'Repaired source differs from actual failed runtime request; do not publish'
ready['runtime_cann']=str(original/'jit/runtime-cann')
ready['cache_repair']=dict(reason='BS32 low_latency=True sets interleave_nz=True in pinned native source',source_modified=False,actual_failed_request_matches=actual_match,added_keys=sorted(new_keys-old_keys),retired_manifest_keys=sorted(old_keys-new_keys))
(cache/'prepared.json').write_text(json.dumps(ready,indent=2))
archive=build/'repaired-jit.tar.gz'
with tarfile.open(archive,'w:gz') as target:
 target.add(cache/'prepared.json',arcname='prepared.json')
 for entry in ready['entries']:target.add(cache/'cache'/entry['entry'],arcname='cache/'+entry['entry'])
out=dict(stage='smallbs_cache_repair_offline_complete',pass_=True,npu_initialized=False,resources_reserved=False,commit='409f609c672d16b368ea97001daa91b7e8c94012',cache_entries=len(ready['entries']),native_sha256=ready['extension_sha256'],archive=str(archive),archive_bytes=archive.stat().st_size,archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),seconds=time.monotonic()-began,repair=ready['cache_repair'])
(build/'repair-result.json').write_text(json.dumps(out,indent=2));print(json.dumps(out))
'''

def source():
 payload={n:base64.b64encode(s.encode()).decode() for n,s in files().items()}
 build=BUILD_SOURCE.replace('BUILD_ROOT',repr(BUILD)).replace('ARTIFACT_ROOT',repr(retry.cfg.ARTIFACT_ROOT))
 host=r'''import base64,json,pathlib,subprocess
root=pathlib.Path(BUILD_ROOT)
install='import base64,pathlib;r=pathlib.Path('+repr(str(root))+');r.mkdir(parents=True,exist_ok=True)\nfor n,b in '+repr(PAYLOAD_VALUE)+'.items():(r/n).write_bytes(base64.b64decode(b))\n'
p=subprocess.run(['docker','exec','-i','deepep_test','python3','-B','-'],input=install,capture_output=True,text=True,timeout=20);assert p.returncode==0,p.stderr[-900:]
source=BUILD_CODE
wrapper='import sys;sys.path.insert(0,'+repr(str(root))+')\n'+source
p=subprocess.run(['docker','exec','-i','-e','CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts','-e','TMPDIR=/dev/shm','deepep_test','bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 -B -'],input=wrapper,capture_output=True,text=True,timeout=600)
assert p.returncode==0,'Offline repair failed: '+p.stderr[-2200:]+' '+p.stdout[-1000:]
result=json.loads(p.stdout);assert result['pass_']
root.mkdir(parents=True,exist_ok=True)
p=subprocess.run(['docker','cp','deepep_test:'+result['archive'],result['archive']],capture_output=True,text=True,timeout=30);assert p.returncode==0,p.stderr[-800:]
print(json.dumps(result))
'''.replace('BUILD_ROOT',repr(BUILD)).replace('PAYLOAD_VALUE',repr(payload)).replace('BUILD_CODE',repr(build))
 return '''import hashlib,json,pathlib,subprocess
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.57','python3 -B -'],input=HOST_SOURCE,capture_output=True,text=True,timeout=650);assert p.returncode==0,p.stderr[-2500:]
result=json.loads(p.stdout);target=pathlib.Path(result['archive']);target.parent.mkdir(parents=True,exist_ok=True)
p=subprocess.run(['scp','-o','BatchMode=yes','root@7.248.102.57:'+str(target),str(target)],capture_output=True,text=True,timeout=60);assert p.returncode==0,p.stderr[-700:]
assert hashlib.sha256(target.read_bytes()).hexdigest()==result['archive_sha256']
(target.parent/'repair-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''.replace('HOST_SOURCE',repr(host))

if __name__=='__main__':
 result=jump(source(),730)
 (WORK/'cache-repair-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 print(json.dumps(result))
