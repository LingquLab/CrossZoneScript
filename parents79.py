"""Read only the ancestry of currently occupying communication test workers."""
import argparse,json,runpy
from pathlib import Path
code=r"""
import json,pathlib,socket,subprocess
assert socket.gethostname()=='root-79'
known={'scatter_test','all_gather_test','reduce_scatter_test'}
ps={}
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 try:
  exe=(p/'exe').resolve(strict=True)
  st=(p/'stat').read_text().rsplit(') ',1)[1].split()
  args=(p/'cmdline').read_bytes().split(b'\0')
  ps[int(p.name)]={'pid':int(p.name),'ppid':int(st[1]),'state':st[0],'exe':str(exe),'scripts':[v.decode(errors='replace') for v in args if v.endswith((b'.py',b'.sh'))][:4],'children':[]}
 except (OSError,ValueError):continue
for pid,d in ps.items():
 if d['ppid'] in ps:ps[d['ppid']]['children'].append(pathlib.Path(d['exe']).name)
out={}
for pid,d in ps.items():
 if pathlib.Path(d['exe']).name not in known:continue
 for i in range(5):
  if pid<=1 or pid not in ps:break
  v=ps[pid].copy();v['children']=sorted(set(v['children']));out[pid]=v;pid=v['ppid']
print(json.dumps({'read_only':True,'processes':list(out.values())[:48]},separators=(',',':')))
"""
p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);p.parse_args()
remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
r=remote('root@90.90.93.79',['python3','-c',code],timeout=40)
assert r.returncode==0
out=json.loads(r.stdout);print(json.dumps(out,separators=(',',':')))
