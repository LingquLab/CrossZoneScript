"""读取跨 pod 候选节点当前运行的兼容容器，不启动 NPU 或恢复已停止容器。"""
import base64
import datetime
import json
import sys
import time
from pathlib import Path

folder = Path(__file__).resolve().parent
sys.path.insert(0, str(folder.parent / 'ep16_smoke'))
from auth import run_jump

not_before = datetime.datetime(2026, 12, 17, 4, tzinfo=datetime.timezone.utc).timestamp()
while time.time() < not_before:
    time.sleep(min(15, not_before - time.time()))
base = Path('D:/project/moegaMoePod/benchMark测试/tilexr-copy-trace-pod3-20261217')
base.mkdir(parents=True, exist_ok=True)
node = (folder.parent / 'tilexr_mte3_pods/inventory_node.py').read_text()
node = node.replace("'pod0' if suffix<=64", "'pod3' if suffix<=64")
compile(node, 'inventory_node', 'exec')
node64 = base64.b64encode(node.encode()).decode()
remote = '''from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import datetime,json,shlex,subprocess,uuid
stage=Path('/dev/shm/tilexr-warm20-inventory-4abdd6b8-'+uuid.uuid4().hex[:8]);stage.mkdir()
node64=__NODE64__
def inspect(suffix):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p','2222' if suffix==53 else '22','root@7.248.102.'+str(suffix),'python3 -c '+shlex.quote(code)+' '+str(suffix)],capture_output=True,text=True,timeout=155)
 (stage/('node-%d.stdout.log'%suffix)).write_text(p.stdout);(stage/('node-%d.stderr.log'%suffix)).write_text(p.stderr)
 try:r=json.loads(p.stdout)
 except ValueError:r=dict(host='7.248.102.'+str(suffix),suffix=suffix,port=2222 if suffix==53 else 22,pod='pod1' if suffix<=56 else ('pod3' if suffix<=64 else 'pod2'),occupancy='unknown',read_exit=p.returncode)
 return r
with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(inspect,range(57,65)))
r=dict(read_only=True,npu_started=False,checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),hosts=rows)
(stage/'result.json').write_text(json.dumps(r,indent=2));print(json.dumps(r))
'''.replace('__NODE64__', repr(node64))
compile(remote, 'inventory_jump', 'exec')
record = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=360))
path = base / 'inventory-v1.json'
path.write_text(json.dumps(record, indent=2), encoding='utf-8')
summary = dict(read_only=True, npu_started=False, checked_at=record['checked_at'], revision='8904612fdcb990b00028379e23725e36e7d9100f', hosts=[])
for row in record['hosts']:
    item = {key: row[key] for key in ('host', 'suffix', 'port', 'pod', 'occupancy', 'read_exit', 'driver_version') if key in row}
    compatible = [env for env in row.get('environments', []) if env.get('sdk') == '/usr/local/Ascend/cann-9.3.0.P257' and env.get('device_nodes') == list(range(8)) and env.get('image_id')]
    compatible.sort(key=lambda env:(env['container'] != 'megamoe_hzy_p257',env['container']))
    item['compatible_containers'] = len(compatible)
    item['selected_environment'] = {key:compatible[0][key] for key in ('container','image_id','sdk','python')} if compatible else None
    summary['hosts'].append(item)
summary['evidence_saved'] = str(path)
text=json.dumps(summary)
assert len(text.encode('utf-8')) < 12000
print(text)
