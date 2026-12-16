"""只读检查两端启动器的有界日志，确认失败位置和进程归属。"""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).parent.parent/'ep16_smoke'))
from auth import run_jump
remote='''import json,shlex,subprocess
from pathlib import Path
stage=Path('/dev/shm/gemm-ep16-samepod-4abdd6b8-run-v1')
config=json.loads((stage/'selected.json').read_text())
result=dict(read_only=True,new_benchmark_started=False,nodes=[])
for node in config['nodes']:
 code="""import json
from pathlib import Path
control=Path('/dev/shm')/(RUN_ID+'-control')
result=dict(launch_exists=(control/'launch.json').exists())
if result['launch_exists']:result['launch']=json.loads((control/'launch.json').read_text())
log=control/'supervisor.log'
if log.exists():result['log']=dict(bytes=log.stat().st_size,tail=[s[:500] for s in log.read_text(errors='replace').splitlines()[-14:]])
print(json.dumps(result))
""".replace('RUN_ID',repr(config['run_id']))
 command='python3 -c '+shlex.quote(code)
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),'root@'+node['host'],command],capture_output=True,text=True,timeout=25)
 row=json.loads(p.stdout) if p.returncode==0 else dict(read_exit=p.returncode)
 row['host']=node['host'];result['nodes'].append(row)
print(json.dumps(result))
'''
result=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=70))
path=Path('D:/project/moegaMoePod/benchMark测试/gemm-ep16-samepod-20261216/launcher-observation-v1.json')
path.write_text(json.dumps(result,indent=2),encoding='utf-8');result['evidence_saved']=str(path)
print(json.dumps(result))
