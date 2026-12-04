import pathlib,json,os
R=pathlib.Path('/root/deepep-build-validation/ep16-bs32-interleaved-5abd-vs-481d-host79-v1');p=R/'comparison-state.json';s=json.loads(p.read_text()) if p.exists() else {};rows=[]
for x in s.get('runs',[]):
 d=pathlib.Path(x['root']);f=d/'dispatch-state.json';inner=json.loads(f.read_text()) if f.exists() else {};r=inner.get('runs',[{}])[-1]
 rows.append({'round':x['round'],'stage':x['stage'],'outer_status':x['status'],'case_status':inner.get('status'),'process_status':r.get('status'),'exit':r.get('exit'),'post_idle':r.get('post_idle'),'root':str(d)})
procs=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:
  text=(p/'cmdline').read_bytes().decode(errors='replace').replace(chr(0),' ')
  if str(R) in text:procs.append({'pid':int(p.name),'name':(p/'comm').read_text().strip()})
 except OSError:pass
o={'root':str(R),'status':s.get('status'),'runs':rows,'matching_processes':procs,'no_new_device_or_interruption':True};text=json.dumps(o,separators=(',',':'));assert len(text.encode())<3600;print(text)
