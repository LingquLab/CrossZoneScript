"""Read the already-built cache set and compare identities without rebuilding."""
import json
import repair_smallbs_cache as repair
from prepare import WORK,jump

PROBE=r'''import hashlib,json,pathlib,re
build=pathlib.Path(BUILD_ROOT);original=pathlib.Path(ARTIFACT_ROOT)/'m128'
old=json.loads((original/'jit/prepared.json').read_text());new=json.loads((build/'jit/prepared.json').read_text())
def tag(e):return (e.get('bs'),e.get('combine_urma'),e.get('dispatch_urma'),e['entry'].split('.',1)[0])
old_by={tag(e):e for e in old['entries']};rows=[]
for entry in new['entries']:
 prior=old_by.get(tag(entry));b=build/'jit/cache'/entry['entry']
 if prior is None:
  rows.append(dict(kind=tag(entry)[-1],bs=entry.get('bs'),combine_urma=entry.get('combine_urma'),dispatch_urma=entry.get('dispatch_urma'),timer=entry.get('timer'),new_key=entry['entry'],new_variant_not_in_original_manifest=True))
  continue
 a=original/'jit/cache'/prior['entry']
 before=(a/'kernel.asc').read_text();after=(b/'kernel.asc').read_text();ma=json.loads((a/'meta.json').read_text());mb=json.loads((b/'meta.json').read_text())
 pa=re.search(r'mega_moe_impl<([^>]+)>',before);pb=re.search(r'mega_moe_impl<([^>]+)>',after)
 arguments=[]
 if pa and pb:
  x=[v.strip() for v in pa[1].split(',')];y=[v.strip() for v in pb[1].split(',')]
  arguments=[dict(index=i,previous=u,current=v) for i,(u,v) in enumerate(zip(x,y)) if u!=v]
 rows.append(dict(kind=tag(entry)[-1],bs=entry.get('bs'),combine_urma=entry.get('combine_urma'),old_key=prior['entry'],new_key=entry['entry'],changed_key=prior['entry']!=entry['entry'],source_equal=before==after,argument_changes=arguments,compiler_info_equal=ma['compiler_info']==mb['compiler_info'],compiler_options_equal=ma['compiler_options']==mb['compiler_options'],old_include_dirs=ma['config']['include_dirs'],new_include_dirs=mb['config']['include_dirs'],old_signature=ma['config']['extra_signature'],new_signature=mb['config']['extra_signature'],interleave_nz=entry.get('interleave_nz'),committed=(b/'.committed').is_file(),object_matches=hashlib.sha256((b/'kernel.o').read_bytes()).hexdigest()==entry['sha256'],native_cache_key_verified=entry.get('native_cache_key_verified')))
requested=original/'jit/tmp/907367-8daa63b7-2836d0c8-af5968a9/kernel.asc'
actual=dict(file_exists=requested.is_file())
if requested.is_file():
 entry=next(e for e in new['entries'] if e.get('bs')==32 and e.get('combine_urma'))
 actual['matches_repaired_source']=requested.read_bytes()==(build/'jit/cache'/entry['entry']/'kernel.asc').read_bytes()
print(json.dumps(dict(rows=rows,native_cache_key_check=new.get('native_cache_key_check'),actual_runtime_request=actual)))
'''

if __name__=='__main__':
 probe=PROBE.replace('BUILD_ROOT',repr(repair.BUILD)).replace('ARTIFACT_ROOT',repr(repair.retry.cfg.ARTIFACT_ROOT))
 host='''import subprocess
p=subprocess.run(['docker','exec','-i','deepep_test','python3','-B','-'],input=PROBE_CODE,capture_output=True,text=True,timeout=20)
assert p.returncode==0,p.stderr[-1800:]
print(p.stdout)
'''.replace('PROBE_CODE',repr(probe))
 code='''import json,subprocess
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.57','python3 -B -'],input=HOST_CODE,capture_output=True,text=True,timeout=35)
assert p.returncode==0,p.stderr[-2200:]
print(json.dumps(dict(read_only=True,npu_initialized=False,rebuild_started=False,evidence=json.loads(p.stdout))))
'''.replace('HOST_CODE',repr(host))
 result=jump(code,50)
 (WORK/'repaired-cache-diagnostics.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 print(json.dumps(result))
