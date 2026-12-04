import pathlib,json,subprocess,shlex,os
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-host188-v1');D=R/'installed-BS32';roots=[]
for p in pathlib.Path('/usr/local/Ascend').iterdir():
 if p.is_dir() and any(k in p.name.lower() for k in ['cann','toolkit','ops']):
  resolved=p.resolve()
  if str(resolved) not in [x['real'] for x in roots]:roots.append({'path':str(p),'real':str(resolved),'setenv':(p/'set_env.sh').exists()})
base=pathlib.Path('/usr/local/Ascend/cann-9.2.T101');matches=[]
for folder in [base/'opp',base/'x86_64-linux',pathlib.Path('/usr/local/Ascend/ascend-toolkit')]:
 if not folder.exists():continue
 for dirpath,dirs,files in os.walk(folder,followlinks=False):
  dirs[:]=[x for x in dirs if x not in ['python','site-packages','__pycache__','.git']]
  for name in files:
   if 'arange' in name.lower() or name in ['liboptiling.so','libopapi.so','version.info'] and ('tiling' in dirpath or name=='libopapi.so'):matches.append({'path':str(pathlib.Path(dirpath)/name),'real':str((pathlib.Path(dirpath)/name).resolve()),'bytes':(pathlib.Path(dirpath)/name).stat().st_size})
# Check actual tiling library dependency failures without loading or editing it.
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(R/'environment-installed.sh'))+' >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x);deps=[]
for x in matches:
 if pathlib.Path(x['path']).name=='liboptiling.so':
  p=subprocess.run(['ldd',x['path']],env=env,capture_output=True,text=True,timeout=30);(D/('ldd-optiling-'+str(len(deps))+'.txt')).write_text(p.stdout+p.stderr);deps.append({'path':x['path'],'exit':p.returncode,'missing':[z.strip() for z in p.stdout.splitlines() if 'not found' in z]})
log=next(pathlib.Path('/root/ascend/log/debug/plog').glob('*2436200*'));lines=log.read_text(errors='replace').splitlines();load=[x[:350] for x in lines if any(k in x.lower() for k in ['optiling','dlopen','libtiling','opp path','tiling so','libopapi'])]
o={'installed_roots':roots,'Arange_and_tiling_files':matches,'tiling_ldd':deps,'existing_loader_log':load[:12],'read_only':True,'no_kernel_launch':True};(D/'opp-inventory.json').write_text(json.dumps(o,indent=2));o['Arange_and_tiling_files']=matches[:13];o['existing_loader_log']=load[:4];t=json.dumps(o,separators=(',',':'));assert len(t.encode())<3950;print(t)
