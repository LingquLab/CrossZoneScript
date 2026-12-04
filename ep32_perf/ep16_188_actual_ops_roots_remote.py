import pathlib,json,re
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-6b254ec584c3-host188-v1');D=R/'BS32'
roots=['/usr/local/Ascend/cann-9.2.T101','/home/c00950756/CANN-9.3.0-B070/cann-9.3.0','/home/f00981900/cann']
items=[]
for name in roots:
 p=pathlib.Path(name);item={'root':name,'exists':p.exists(),'versions':[],'registrations':[],'host_libs':[]}
 if p.exists():
  choices=[p,p/'latest']
  for q in choices:
   if not q.exists():continue
   for rel in ['compiler/version.info','opp/version.info','runtime/version.info']:
    f=q/rel
    if f.is_file():item['versions'].append({'path':str(f),'text':f.read_text(errors='replace')[:500]})
   host=q/'opp/built-in/op_impl/ai_core/tbe/op_host/lib/linux/x86_64'
   if host.exists():item['host_libs'] += [str(f) for f in sorted(host.glob('*.so'))]
   config=q/'opp/built-in/op_impl/ai_core/tbe/config/ascend950'
   for f in sorted(config.glob('*.json')):
    text=f.read_text(errors='replace');counts={k:len(re.findall(k,text,re.I)) for k in ['Arange','Cast']}
    if any(counts.values()):item['registrations'].append({'path':str(f),'counts':counts})
 items.append(item)
f=pathlib.Path('/var/log/ascend_seclog/ascend_install.log');lines=f.read_text(errors='replace').splitlines();exact=[x[:400] for x in lines if '2026-12-04' in x and re.search(r'\[OpsBase\]',x)]
o={'status':'READ_ONLY_ACTUAL_OPS_ROOTS','roots':items,'today_opsbase':exact,'no_environment_change_or_launch':True};(D/'actual-ops-roots.json').write_text(json.dumps(o,indent=2))
for x in items:
 x['versions']=[{'path':v['path'],'text':v['text'][:160]} for v in x['versions'][:3]];x['host_libs']=[pathlib.Path(v).name for v in x['host_libs'][:10]]
o['today_opsbase']=exact[-10:];s=json.dumps(o,separators=(',',':'));assert len(s.encode())<3800;print(s)
