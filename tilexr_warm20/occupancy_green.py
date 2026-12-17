"""只读查询三个 pod 的逐卡进程占用；失败或无法识别时报告 unknown。"""
import base64
import datetime
import json
from pathlib import Path
import sys
import uuid

folder = Path(__file__).resolve().parent
sys.path.insert(0, str(folder.parent / 'ep16_smoke'))
from auth import run_jump

source = (folder.parent / 'tilexr_mte3_pods/inventory_node.py').read_text(encoding='utf-8')
source = source.split("p=subprocess.run(['docker','ps'")[0]
source = source.replace("'pod0' if suffix<=64", "'pod3' if suffix<=64")
source += '\nprint(json.dumps(row))\n'
compile(source, 'occupancy_node', 'exec')
remote = '''import datetime,json,shlex,subprocess
from concurrent.futures import ThreadPoolExecutor
probe64=__PROBE64__
def inspect(suffix):
 try:
  code='import base64;exec(base64.b64decode('+repr(probe64)+'))'
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p','2222' if suffix==53 else '22','root@7.248.102.'+str(suffix),'python3 -c '+shlex.quote(code)+' '+str(suffix)],capture_output=True,text=True,timeout=35)
  if p.returncode:raise ValueError('SSH probe failed')
  row=json.loads(p.stdout)
 except (ValueError,OSError,subprocess.TimeoutExpired):
  row=dict(host='7.248.102.'+str(suffix),suffix=suffix,pod='pod1' if suffix<=56 else ('pod3' if suffix<=64 else 'pod2'),occupancy='unknown',devices=[dict(device=i,state='unknown') for i in range(8)])
 row['checked_at']=datetime.datetime.now(datetime.timezone.utc).isoformat()
 return row
with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(inspect,range(53,69)))
print(json.dumps(dict(read_only=True,npu_started=False,new_benchmark_started=False,checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),hosts=rows)))
'''.replace('__PROBE64__', repr(base64.b64encode(source.encode()).decode()))
compile(remote, 'occupancy_jump', 'exec')
record = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=100))
base = Path('D:/project/moegaMoePod/benchMark测试/tilexr-warm20-measure80-20261217/occupancy')
base.mkdir(parents=True, exist_ok=True)
name = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8] + '.json'
path = base / name
path.write_text(json.dumps(record, indent=2), encoding='utf-8')
summary = dict(read_only=True, npu_started=False, new_benchmark_started=False, checked_at=record['checked_at'], hosts=[])
for row in record['hosts']:
    item = {key: row[key] for key in ('host', 'pod', 'occupancy', 'checked_at')}
    for state in ('idle', 'busy', 'unknown'):
        item[state + '_devices'] = [d['device'] for d in row['devices'] if d['state'] == state]
    summary['hosts'].append(item)
summary['idle_hosts'] = [row['host'] for row in summary['hosts'] if row['occupancy'] == 'idle']
summary['idle_devices'] = sum(len(row['idle_devices']) for row in summary['hosts'])
summary['unknown_devices'] = sum(len(row['unknown_devices']) for row in summary['hosts'])
summary['evidence_saved'] = str(path)
print(json.dumps(summary))
