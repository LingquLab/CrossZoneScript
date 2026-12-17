"""只读确认中止批次的归属进程和额外错误，不清理进程或访问新设备。"""
import json
from pathlib import Path
import subprocess
import sys

config = json.loads(sys.argv[1])
node = config['node']
owned = []
for proc in Path('/proc').iterdir():
    if not proc.name.isdigit():
        continue
    try:
        env = dict(item.split(b'=', 1) for item in (proc / 'environ').read_bytes().split(bytes([0])) if b'=' in item)
        if env.get(b'TILEXR_TEST_RUN_ID') == config['run_id'].encode() and env.get(b'MEGAMOE_TEST_ROOT') == config['root'].encode():
            owned.append(int(proc.name))
    except (OSError, ValueError):
        pass
code = '''import json
from pathlib import Path
folder=Path(__ROOT__)/__NAME__
errors=[];closed=[]
for log in folder.glob('rank*.log'):
 for line in log.read_text(errors='replace').splitlines():
  if any(word in line for word in ['peer send failed','mismatch_offset','error code','Execution_Error','UB LINK ERROR']):errors.append(dict(log=log.name,line=line[:250]))
  try:row=json.loads(line)
  except ValueError:continue
  if isinstance(row,dict) and row.get('stage')=='closed':closed.append(row)
print(json.dumps(dict(log_error_count=len(errors),log_errors=errors[:4],closed=closed)))
'''.replace('__ROOT__', repr(config['root'])).replace('__NAME__', repr(config['name']))
process = subprocess.run(['docker', 'exec', '-i', node['container'], node['python'], '-'],
                         input=code, capture_output=True, text=True, timeout=25)
assert process.returncode == 0, 'Saved rank logs are unavailable'
result = json.loads(process.stdout)
result.update(host=node['host'], owned_remaining=len(owned), owned_pids=owned)
print(json.dumps(result))
