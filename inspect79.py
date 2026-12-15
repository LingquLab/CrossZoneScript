"""Read failed cleanup receipts and one current snapshot, without cleanup or launches."""
import argparse,json,runpy
from pathlib import Path
code=r"""
import json,pathlib,socket,sys
assert socket.gethostname()=='root-79'
base=pathlib.Path('/root')
rows=[]
for file in sorted(base.glob('operator-full-d208c9a09034-trial512*-release.json')):
 d=json.loads(file.read_text())
 row={'trial':file.name,'phase':d.get('phase'),'error':d.get('error'),'signal_count':len(d.get('signals',[]))}
 for key in ('before','after'):
  s=d.get(key,{})
  row[key]={'npu_busy':s.get('npu_busy'),'entries':s.get('resource_owner_entries'),'handles':len(s.get('device_handles',{})),'processes':[{'pid':v['pid'],'ppid':v['ppid'],'name':v['name'],'exe':pathlib.Path(v['executable']).name} for v in list(s.get('processes',{}).values())[:12]]}
 rows.append(row)
 if len(rows)==10:break
# Load only function definitions from the pinned cleanup script, never its side effects.
source=sys.stdin.read()
prefix=source.split("\nstate={'host':",1)[0]
sys.argv=['snapshot-only','inspect-readonly','root-79']
ns={};exec(compile(prefix,'snapshot-functions','exec'),ns)
snapshot=ns['compact'](ns['snapshot']()) if 'compact' in ns else ns['snapshot']()
if 'processes' in snapshot and isinstance(snapshot['processes'],dict):
 snapshot['processes']=[{'pid':v['pid'],'ppid':v['ppid'],'name':v['name'],'exe':pathlib.Path(v['executable']).name} for v in list(snapshot['processes'].values())[:24]]
for key in ('boot_id','device_handles'):snapshot.pop(key,None)
print(json.dumps({'read_only':True,'receipts':rows,'current':snapshot},separators=(',',':')))
"""
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);p.parse_args()
 remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
 payload=(Path(__file__).parent/'shared24/release_devices79.py').read_bytes()
 result=remote('root@90.90.93.79',['python3','-c',code],payload,timeout=70)
 Path('inspect79.log').write_bytes(result.stderr)
 assert result.returncode==0,'read-only inspection failed, retained inspect79.log'
 value=json.loads(result.stdout)
 out=json.dumps(value,separators=(',',':'))
 assert len(out.encode())<22000
 print(out)
if __name__=='__main__':main()
