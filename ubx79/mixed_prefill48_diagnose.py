"""读取已失败请求的保存证据，不重复上传、编译或测试。"""
import json,subprocess,sys
from pathlib import Path
from shared_jetty48_abcabc_wqe16_run import SSH,STAGE
run=Path(r'D:\ChenBohao\02-TileXR\harness\plugins\cross-zone-development\.state\ac4a05c5-f189-4839-8087-a00c7b1a31a8\runs\ubx79-ep16-mixed-prefill48-first\1\execution')
out={'read_only':True,'green_saved':{}}
for name,cap in [('stderr.log',3800),('stdout.log',1200)]:
 p=run/name
 if p.is_file():out['green_saved'][name]=p.read_text(errors='replace')[-cap:]
for name in ['mixed-prefill48-build.log','mixed-prefill48-build-output.log']:
 p=STAGE/name
 if p.is_file():out['green_saved'][name]=p.read_text(errors='replace')[-1200:]
state=STAGE/'mixed-prefill48-deploy-state.json'
if state.is_file():
 d=json.loads(state.read_text())
 assert d['revision']=='166fd616568c3fc09163361dbcb458596c04a014'
 remote=d['remote'];assert remote.startswith('/root/ubx79-mixed-prefill48-166fd61-')
 script=r'''
import json,os
from pathlib import Path
root=Path(ROOT)
out=dict(workspace=str(root),state={},build_errors={},attempts=[],active=[])
for name in ['build-status.json','build-artifacts.json','current-attempt.json','verified-result.json']:
 p=root/name
 if p.exists():
  v=json.loads(p.read_text())
  if name=='verified-result.json':v={k:v[k] for k in ['revision','requested_case_passed','attempt','summary']}
  out['state'][name]=v
for name in ['configure.log','compile.log']:
 p=root/name
 if p.exists():
  rows=p.read_text(errors='replace').splitlines()
  errors=[v for v in rows if any(t in v.lower() for t in ['error:','error ','fatal','undefined reference','not found'])]
  out['build_errors'][name]=dict(lines=len(rows),errors=errors[:12],tail=rows[-7:])
for d in sorted(root.glob('prefill-attempt-*'))[-2:]:
 a=dict(name=d.name)
 p=d/'receipt.json'
 if p.exists():a['receipt']=json.loads(p.read_text())
 p=d/'controller.log'
 if p.exists():a['controller_tail']=p.read_text(errors='replace').splitlines()[-8:]
 logs=[]
 for p in sorted((d/'output').glob('rank*.log')):
  rows=p.read_text(errors='replace').splitlines()
  errors=[x for x in rows if 'error' in x.lower() or 'failed' in x.lower()]
  if errors:logs.append(dict(name=p.name,errors=errors[:2],tail=rows[-2:]))
 a['rank_errors']=logs[:5]
 a['summary_exists']=(d/'output/summary.json').is_file()
 out['attempts'].append(a)
for p in Path('/proc').glob('[0-9]*/cmdline'):
 try:
  if str(root).encode() in p.read_bytes():out['active'].append(int(p.parent.name))
 except OSError:pass
print(json.dumps(out))
'''.replace('Path(ROOT)','Path('+repr(remote)+')')
 p=subprocess.run(SSH+['root@90.90.93.79','python3 -B -'],input=script.encode(),capture_output=True,timeout=60)
 if p.returncode:out['ssh']=dict(exit=p.returncode,error=p.stderr.decode(errors='replace')[-700:])
 else:out['server']=json.loads(p.stdout)
txt=json.dumps(out)
assert len(txt.encode())<14500
print(txt)
