import pathlib,json,re
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-985d7af1eeb6-host79-v1');D=R/'BS32';state=json.loads((R/'dispatch-state.json').read_text());run=state['runs'][-1];assert state['status']=='STOPPED' and run['B']==32
hits=[]
for name in ['process.stderr','process.stdout']:
 p=D/name;lines=p.read_text(errors='replace').splitlines()
 for i,line in enumerate(lines):
  if re.search(r'(?<![A-Za-z])(?:fatal )?error:',line,re.I) and 'Panic error' not in line and 'Assertion error' not in line:
   hits.append({'log':str(p),'line':i+1,'context':[x[:650] for x in lines[max(0,i-1):i+5]]})
   if len(hits)>=4:break
 if len(hits)>=4:break
info={'revision':state['revision'],'status':'JIT_COMPILE_FAILED_NO_CORRECTNESS_RESULT','B':run['B'],'exit':run.get('exit'),'post_idle':run.get('post_idle'),'errors':hits,'no_replay':True};(D/'compile-first-errors.json').write_text(json.dumps(info,indent=2))
info['errors']=hits[:2]
for x in info['errors']:x['context']=[v[:480] for v in x['context'][:4]]
s=json.dumps(info,separators=(',',':'));assert len(s.encode())<3400;print(s)
