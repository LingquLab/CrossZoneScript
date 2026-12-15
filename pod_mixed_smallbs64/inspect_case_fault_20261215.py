"""Read first exception lines and cleanup from the exact failed B32+C32 run."""
import json
import retry_20261215 as retry
from prepare import WORK,jump

RUN='20261215T004343085496Z-m128-bs32-baseline-prestarted'

if __name__=='__main__':
 probe='''import json,pathlib
folder=pathlib.Path(ROOT_VALUE)/'runtime/results'/RUN_VALUE
out={}
for rank in RANKS_VALUE:
 p=folder/('rank'+format(rank,'04d')+'-error.txt')
 if p.is_file():
  text=p.read_text(errors='replace');out[str(rank)]=dict(bytes=len(text.encode()),head=text[:5000],tail=text[-600:])
print(json.dumps(out))
'''.replace('ROOT_VALUE',repr(retry.cfg.ROOT)).replace('RUN_VALUE',repr(RUN))
 host='''import json,subprocess
p=subprocess.run(['docker','exec','-i',CONTAINER_VALUE,'python3','-B','-'],input=PROBE_VALUE,capture_output=True,text=True,timeout=15);assert p.returncode==0,p.stderr[-800:]
print(p.stdout)
'''
 code='''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,pathlib,subprocess
root=pathlib.Path(MIX_ROOT);state=json.loads((root/'benchmark-state.json').read_text());active=state.get('active_case',{})
assert active['run_id']==RUN_ID
def one(item):
 host,container,ranks=item
 probe=PROBE_CODE.replace('RANKS_VALUE',repr(ranks))
 source=HOST_CODE.replace('CONTAINER_VALUE',repr(container)).replace('PROBE_VALUE',repr(probe))
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=source,capture_output=True,text=True,timeout=25);assert p.returncode==0,p.stderr[-900:]
 return dict(host=host,errors=json.loads(p.stdout))
with ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(one,[('7.248.102.65','openeuler-vllm-ascend-26.3.0.B063',[0]),('7.248.102.57','deepep_test',[32])]))
print(json.dumps(dict(read_only=True,test_relaunched=False,observed_at_utc=datetime.now(timezone.utc).isoformat(),stage=state['stage'],classification=active.get('classification'),cleanup=active.get('cleanup'),cleanup_error=active.get('cleanup_error'),nodes=nodes)))
'''.replace('MIX_ROOT',repr(retry.cfg.ROOT)).replace('RUN_ID',repr(RUN)).replace('PROBE_CODE',repr(probe)).replace('HOST_CODE',repr(host))
 result=jump(code,40)
 (WORK/'case-fault-diagnostics.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 print(json.dumps(result))
