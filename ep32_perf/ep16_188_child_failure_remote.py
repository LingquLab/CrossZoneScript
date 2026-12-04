import pathlib,json,re
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-host188-v1');s=json.loads((R/'dispatch-state.json').read_text());run=s['runs'][-1];D=R/'BS32';output=pathlib.Path(run['output']);files=[]
if output.exists():
 for p in output.rglob('*'):
  if p.is_file():files.append({'path':str(p.relative_to(output)),'bytes':p.stat().st_size})
stderr=(D/'process.stderr').read_text(errors='replace');lines=stderr.splitlines();context=[]
# The early warning lines and traceback are the actual preserved process output.
context=lines[:38]
child=[]
for p in output.rglob('*') if output.exists() else []:
 if p.is_file() and p.stat().st_size<100000 and p.suffix in ['.log','.txt','.json']:
  text=p.read_text(errors='replace')
  if any(x in text for x in ['failed','Traceback','error','Error','SIGTERM']):child.append({'path':str(p),'excerpt':text[-700:]})
logs=[]
for root in ['/root/ascend/log/debug/plog','/root/ascend/log/plog']:
 p=pathlib.Path(root)
 if p.exists():
  for f in sorted(p.glob('*'),key=lambda x:x.stat().st_mtime,reverse=True)[:40]:
   if not f.is_file() or f.stat().st_mtime<1796377960:continue
   with f.open('rb') as h:h.seek(max(0,f.stat().st_size-100000));t=h.read().decode(errors='replace')
   hits=[x[:300] for x in t.splitlines() if re.search(r'ERROR|Error|failed|SIGTERM',x)];
   if hits:logs.append({'path':str(f),'errors':hits[:2]})
o={'status':'READ_ONLY_CHILD_FAILURE','stderr_head':context,'output_files':files[:12],'child_error_files':child[:2],'recent_existing_plog_errors':logs[:3],'stdout_all':(D/'process.stdout').read_text(errors='replace')[:800],'no_replay':True};(D/'child-failure-evidence.json').write_text(json.dumps(o,indent=2));t=json.dumps(o,separators=(',',':'))
if len(t.encode())>3900:o['stderr_head']=context[:22];o['recent_existing_plog_errors']=logs[:2];o['output_files']=files[:5];t=json.dumps(o,separators=(',',':'))
assert len(t.encode())<3950;print(t)
