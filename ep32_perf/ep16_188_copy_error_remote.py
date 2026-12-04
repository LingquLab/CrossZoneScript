import pathlib,json,re
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-6b254ec584c3-host188-v1');D=R/'BS32'
state=json.loads((R/'dispatch-state.json').read_text());run=state['runs'][-1]
text=(D/'process.stderr').read_text(errors='replace');lines=text.splitlines();frames=[]
for i,line in enumerate(lines):
 if 'indices.to(torch.int32)' in line:frames=lines[max(0,i-12):i+5];break
logs=[]
for folder in ['/root/ascend/log/debug/plog','/root/ascend/log/plog']:
 p=pathlib.Path(folder)
 if not p.exists():continue
 for f in sorted(p.glob('*258356*'))[:8]:
  hits=[x for x in f.read_text(errors='replace').splitlines() if re.search(r'ERROR.*(InplaceCopy|tiling function|CopyAiCore|GetWorkspace|561103)',x)]
  if hits:
   logs.append({'path':str(f),'hits':hits[:6]})
   if len(logs)==2:break
 if len(logs)==2:break
out=pathlib.Path(run['output']);reports=[]
if out.exists():
 for f in sorted(out.rglob('result.json'))[:2]:
  obj=json.loads(f.read_text());reports.append({'path':str(f),'phase':obj.get('phase'),'failed_phase':obj.get('failed_phase'),'error':str(obj.get('error',''))[:350]})
o={'status':'READ_ONLY_COPY_FIRST_ERROR','revision':state['revision'],'frames':frames,'plog':logs,'reports':reports,'no_replay':True}
(D/'copy-error-evidence.json').write_text(json.dumps(o,indent=2))
o['frames']=[x[:220] for x in frames[-10:]];o['plog']=[{'path':x['path'],'hits':[z[:380] for z in x['hits'][:4]]} for x in logs[:1]]
s=json.dumps(o,separators=(',',':'));assert len(s.encode())<3600;print(s)
