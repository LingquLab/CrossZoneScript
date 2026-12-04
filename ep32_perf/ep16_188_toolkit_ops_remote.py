import pathlib,json,os,subprocess
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-host188-v1');D=R/'installed-BS32';rows=[]
for root in ['/usr/local/Ascend/ascend-toolkit','/usr/local/Ascend/cann-9.2.T101']:
 p=pathlib.Path(root);entries=[]
 for z in p.iterdir():entries.append({'name':z.name,'link':z.is_symlink(),'real':str(z.resolve())})
 versions=[];files=[]
 for base in [p,p/'latest',p/'9.2.0',p/'9.3.0']:
  for x in [base/'compiler/version.info',base/'version.info',base/'opp/version.info',base/'opp/vendors/config.ini']:
   if x.is_file():versions.append({'path':str(x),'text':x.read_text(errors='replace')[:260]})
 # Follow only bounded toolkit link roots, avoid recursive cycles.
 roots={p.resolve()}
 for z in p.iterdir():
  if z.is_dir() and z.name in ['latest','9.2.0','9.3.0','opp','8.5.0']:roots.add(z.resolve())
 for b in roots:
  for dp,dirs,names in os.walk(b,followlinks=False):
   dirs[:]=[x for x in dirs if x not in ['site-packages','python','__pycache__','.git','examples','docs']]
   for name in names:
    if ('tiling' in name.lower() and name.endswith('.so')) or ('arange' in name.lower() and not name.endswith('.h')) or name=='libopapi.so':
     x=pathlib.Path(dp)/name;files.append({'path':str(x),'real':str(x.resolve()),'exists':x.exists()})
 rows.append({'root':root,'entries':entries,'versions':versions,'operator_files':files})
(D/'toolkit-ops-full.json').write_text(json.dumps(rows,indent=2));o={'toolkits':[{'root':x['root'],'entries':x['entries'][:12],'versions':x['versions'][:5],'operator_file_count':len(x['operator_files']),'operator_files':x['operator_files'][:7]} for x in rows],'no_kernel_launch':True};t=json.dumps(o,separators=(',',':'));assert len(t.encode())<3950;print(t)
