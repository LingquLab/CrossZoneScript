import pathlib,json,os,re
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-6b254ec584c3-host188-v1');C=pathlib.Path('/usr/local/Ascend/cann-9.2.T101')
metadata=[]
for rel in ['opp/version.info','opp/ascend_install.info','ascend_install.info','opp/install.info','share/info','opp/share/info','var/log']:
 p=C/rel
 if p.is_file():metadata.append({'path':str(p),'text':p.read_text(errors='replace')[:2500]})
 elif p.is_dir():
  for f in sorted(p.iterdir())[:25]:
   if f.is_file() and f.stat().st_size<100000 and f.suffix in ('.info','.json'):
    metadata.append({'path':str(f),'text':f.read_text(errors='replace')[:2000]})
installers=[];visited=0
for base in ['/root','/home','/opt','/tmp','/usr/local/Ascend']:
 for root,dirs,files in os.walk(base,followlinks=False):
  depth=len(pathlib.Path(root).relative_to(base).parts);visited+=1
  dirs[:]=[d for d in dirs if not d.startswith('.') and d not in ('proc','sys','node_modules','site-packages','source','build','packages','log','logs')]
  if depth>=3:dirs[:]=[]
  for name in files:
   if re.search(r'(Ascend|CANN|ops[-_](math|tensor|base|legacy))',name,re.I) and name.endswith(('.run','.tar.gz','.whl')):
    f=pathlib.Path(root)/name;installers.append({'path':str(f),'bytes':f.stat().st_size})
  if visited>=3500:break
 if visited>=3500:break
log_evidence=[]
for folder in ['/var/log/ascend_seclog','/var/log/ascend','/usr/local/Ascend/cann-9.2.T101/var/log']:
 p=pathlib.Path(folder)
 if not p.exists():continue
 for f in sorted(p.glob('*'))[:25]:
  if f.is_file() and f.stat().st_size<5000000:
   lines=f.read_text(errors='replace').splitlines()
   hits=[x[:300] for x in lines if re.search(r'(ops.math|ops.tensor|ops.base|ops.legacy|install.*(fail|error)|math.*(install|version)|legacy.*(install|version))',x,re.I)]
   if hits:log_evidence.append({'path':str(f),'hits':hits[-8:]})
o={'status':'READ_ONLY_OPS_PACKAGE_INVENTORY','metadata':metadata,'installer_candidates':installers,'install_log_evidence':log_evidence,'walk_directories':visited,'no_install_or_device_launch':True}
(R/'BS32/ops-package-inventory.json').write_text(json.dumps(o,indent=2))
compact={'status':o['status'],'metadata':[{'path':x['path'],'text':x['text'][:450]} for x in metadata[:5]],'installer_candidates':installers[:7],'install_log_evidence':[{'path':x['path'],'hits':x['hits'][-2:]} for x in log_evidence[:3]],'walk_directories':visited,'evidence':str(R/'BS32/ops-package-inventory.json'),'no_install_or_device_launch':True}
s=json.dumps(compact,separators=(',',':'));assert len(s.encode())<3600;print(s)
