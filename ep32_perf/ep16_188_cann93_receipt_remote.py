import pathlib,json,re
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-6b254ec584c3-host188-cann93-v1');D=R/'BS32';p=R/'dispatch-state.json';s=json.loads(p.read_text()) if p.exists() else {};runs=s.get('runs',[]);r=runs[-1] if runs else {};o={'root':str(R),'status':s.get('status'),'run':{k:v for k,v in r.items() if k not in ['command','first_errors']},'log_paths':{'stdout':str(D/'process.stdout'),'stderr':str(D/'process.stderr')},'no_replay':True}
for kind in ['stdout','stderr']:
 f=D/('process.'+kind);text=f.read_text(errors='replace') if f.exists() else '';lines=text.splitlines();o[kind+'_tail']=text[-650:];hits=[]
 for i,line in enumerate(lines):
  if re.search(r'RuntimeError:|AssertionError:|Error:|error:|EZ[0-9]{4}|EE[0-9]{4}',line):hits=lines[max(0,i-2):i+3];break
 o[kind+'_first_error']=[x[:280] for x in hits[:5]]
reports=[]
if r.get('output'):
 out=pathlib.Path(r['output'])
 for f in sorted(out.rglob('result.json'))[:1]:
  obj=json.loads(f.read_text());reports.append({'path':str(f),'status':obj.get('status'),'correctness':obj.get('correctness'),'failed_phase':obj.get('failed_phase'),'error':str(obj.get('error',''))[:300]})
 f=out/'summary.json'
 if f.is_file():
  obj=json.loads(f.read_text());reports.append({'path':str(f),'status':obj.get('status'),'world_size':obj.get('world_size'),'cases':len(obj.get('results',[]))})
o['reports']=reports;(D/'compact-receipt.json').write_text(json.dumps(o,indent=2));t=json.dumps(o,separators=(',',':'))
if len(t.encode())>3600:
 o['stdout_tail']=o['stdout_tail'][-250:];o['stderr_tail']=o['stderr_tail'][-350:];t=json.dumps(o,separators=(',',':'))
assert len(t.encode())<3900;print(t)
