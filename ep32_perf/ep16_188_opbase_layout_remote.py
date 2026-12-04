import pathlib,json,re
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-6b254ec584c3-host188-v1');items=[]
for name in ['/home/c00950756/CANN-9.3.0-B070/cann','/home/c00950756/CANN-9.3.0-B070/cann-9.3.0','/usr/local/Ascend/cann-9.2.T101']:
 p=pathlib.Path(name);item={'path':name,'real':str(p.resolve()),'exists':p.exists(),'opbase_metadata':[],'opbase_libraries':[],'exact_config_keys':[]}
 if p.exists():
  for rel in ['share/info/opbase','share/info/ops_base','opp/built-in/op_impl/ai_core/tbe/op_host/lib/linux/x86_64','opp/built-in/op_impl/ai_core/tbe/op_tiling/lib/linux/x86_64']:
   q=p/rel
   if not q.exists():continue
   if 'share/info' in rel:
    for f in sorted(q.rglob('*'))[:40]:
     if f.is_file() and f.stat().st_size<100000: item['opbase_metadata'].append({'path':str(f),'text':f.read_text(errors='replace')[:600]})
   else:
    item['opbase_libraries'] += [{'path':str(f),'bytes':f.stat().st_size} for f in sorted(q.glob('*.so')) if re.search(r'base|tiling|legacy',f.name,re.I)]
  for f in sorted((p/'opp/built-in/op_impl/ai_core/tbe/config/ascend950').glob('*.json')):
   try:obj=json.loads(f.read_text())
   except (ValueError,OSError):continue
   keys=[k for k in obj if re.search(r'^Arange|^Cast',k,re.I)]
   if keys:item['exact_config_keys'].append({'file':str(f),'keys':keys[:12]})
 items.append(item)
log=pathlib.Path('/var/log/ascend_seclog/ascend_install.log').read_text(errors='replace').splitlines()
lines=[x[:400] for x in log if '2026-12-04' in x and '[OpsBase]' in x and re.search(r'Input|path|version|uninstall|upgrad',x,re.I)]
o={'status':'READ_ONLY_OPBASE_LAYOUT','roots':items,'upgrade_context':lines,'no_change_or_launch':True};(R/'BS32/opbase-layout.json').write_text(json.dumps(o,indent=2))
for x in items:x['opbase_metadata']=x['opbase_metadata'][:2];x['opbase_libraries']=x['opbase_libraries'][:5];x['exact_config_keys']=x['exact_config_keys'][:3]
o['upgrade_context']=lines[:6]+lines[-3:];s=json.dumps(o,separators=(',',':'))
if len(s.encode())>3700:
 for x in items:x['opbase_metadata']=[]
 s=json.dumps(o,separators=(',',':'))
assert len(s.encode())<3900;print(s)
