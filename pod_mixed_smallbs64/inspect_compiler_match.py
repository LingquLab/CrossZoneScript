"""Compare saved/current compiler identity under existing and clean command environments."""
import json
import mixed_config as cfg
from prepare import WORK,jump

PROBE=r'''import hashlib,json,os,pathlib,subprocess,sys
root=pathlib.Path(ROOT_VALUE);sys.path.insert(0,str(root/'runtime'))
import cache_tools
from constants import CANN,ARTIFACTS
cann=pathlib.Path(CANN);ready=json.loads((pathlib.Path(ARTIFACTS['m128'])/'jit/prepared.json').read_text())
expected=ready['compiler_info'];current=cache_tools.compiler_info(cann)
clear=dict(os.environ);clear.pop('CCC_OVERRIDE_OPTIONS',None)
clean=dict(path=str(cann/'bin/bisheng'),linker_path=str(cann/'bin/ld.lld'),version=subprocess.check_output([str(cann/'bin/bisheng'),'--version'],text=True,stderr=subprocess.STDOUT,env=clear),linker_version=subprocess.check_output([str(cann/'bin/ld.lld'),'--version'],text=True,stderr=subprocess.STDOUT,env=clear))
fields=[]
for key in expected:
 fields.append(dict(field=key,current_matches=current.get(key)==expected[key],clean_matches=clean.get(key)==expected[key],expected=expected[key][:1000],current=str(current.get(key))[:1000],clean=str(clean.get(key))[:1000]))
print('COMPILER_RESULT='+json.dumps(dict(snapshot_matches=ready['snapshot']==ARTIFACTS['m128']+'/snapshot',ccc_override_present='CCC_OVERRIDE_OPTIONS' in os.environ,current_matches=current==expected,clean_matches=clean==expected,fields=fields)))
'''

if __name__=='__main__':
    probe=PROBE.replace('ROOT_VALUE',repr(cfg.ROOT))
    host='''import json,subprocess
p=subprocess.run(['docker','exec','-i','openeuler-vllm-ascend-26.3.0.B063','bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 -B -'],input=PROBE_CODE,capture_output=True,text=True,timeout=35)
assert p.returncode==0,p.stderr[-1800:]
values=[line[len('COMPILER_RESULT='):] for line in p.stdout.splitlines() if line.startswith('COMPILER_RESULT=')];assert len(values)==1
print(json.dumps(json.loads(values[0])))
'''.replace('PROBE_CODE',repr(probe))
    code='''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,subprocess
def one(host):
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=HOST_CODE,capture_output=True,text=True,timeout=50);assert p.returncode==0,p.stderr[-1200:]
 return dict(host=host,**json.loads(p.stdout))
with ThreadPoolExecutor(max_workers=4) as pool:nodes=list(pool.map(one,HOSTS_VALUE))
print(json.dumps(dict(read_only=True,npu_initialized=False,observed_at_utc=datetime.now(timezone.utc).isoformat(),nodes=nodes)))
'''.replace('HOST_CODE',repr(host)).replace('HOSTS_VALUE',repr(cfg.GROUPS['B32']))
    result=jump(code,65)
    (WORK/'compiler-match-diagnostics.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))
