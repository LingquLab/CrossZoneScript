import pathlib,json,subprocess,shlex,os
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-host188-v1');D=R/'installed-BS32';base=pathlib.Path('/usr/local/Ascend/cann-9.2.T101');paths=[base/'opp/built-in/op_impl/ai_core/tbe/op_tiling',base/'opp/built-in/op_impl/ai_core/tbe/op_tiling/lib/linux/x86_64',base/'opp/built-in/op_impl/ai_core/tbe/config/ascend950',base/'opp/vendors',base/'test-ops',base/'opp/built-in/op_proto/lib/linux/x86_64'];rows=[]
for p in paths:
 row={'path':str(p),'exists':p.exists(),'symlink':p.is_symlink(),'real':str(p.resolve()),'children':[]}
 if p.is_dir():
  for x in list(p.iterdir())[:24]:row['children'].append({'name':x.name,'link':x.is_symlink(),'real':str(x.resolve()),'exists':x.exists()})
 rows.append(row)
configs=[]
for p in [base/'opp/vendors/config.ini',base/'opp/built-in/op_impl/ai_core/tbe/op_tiling/lib/linux/x86_64/liboptiling.so']:
 if p.is_file() and p.suffix in ['.ini','.json']:configs.append({'path':str(p),'text':p.read_text(errors='replace')[:800]})
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(R/'environment-installed.sh'))+' >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x);libs=[]
root=base/'opp/built-in/op_impl/ai_core/tbe/op_tiling/lib/linux/x86_64'
if root.exists():
 for p in root.glob('*.so*'):
  z=subprocess.run(['ldd',str(p)],env=env,capture_output=True,text=True,timeout=30);libs.append({'path':str(p),'real':str(p.resolve()),'exit':z.returncode,'missing':[x.strip() for x in z.stdout.splitlines() if 'not found' in x]})
o={'paths':rows,'configs':configs,'tiling_libs':libs,'no_kernel_launch':True};(D/'opp-links.json').write_text(json.dumps(o,indent=2));o['paths']=[{**r,'children':r['children'][:7]} for r in rows];t=json.dumps(o,separators=(',',':'))
if len(t.encode())>3800:o['paths']=[{'path':r['path'],'exists':r['exists'],'real':r['real'],'children':[x['name'] for x in r['children']]} for r in rows];t=json.dumps(o,separators=(',',':'))
assert len(t.encode())<3950;print(t)
