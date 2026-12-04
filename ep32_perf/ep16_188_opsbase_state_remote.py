import pathlib,json,re,subprocess
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-6b254ec584c3-host188-v1');D=R/'BS32'
saved=json.loads((D/'ops-package-inventory.json').read_text());candidates=[x for x in saved['installer_candidates'] if x['bytes']>0 and re.search(r'(ops|cann)',pathlib.Path(x['path']).name,re.I)]
logs=[]
for name in ['ascend_install.log','ascend_all_cann_install.log']:
 p=pathlib.Path('/var/log/ascend_seclog')/name
 if not p.is_file():continue
 lines=p.read_text(errors='replace').splitlines();hits=[]
 for i,line in enumerate(lines):
  if '2026-12-04' in line and re.search(r'OpsBase|ops.base|install-path|install_path',line,re.I):hits.append(line[:320])
 logs.append({'path':str(p),'recent_ops_base':hits[-14:]})
procs=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:
  argv=(p/'cmdline').read_bytes().decode(errors='replace').split('\0');cmd=' '.join(argv)
  if re.search(r'cann.*\.run|ops.base.*(install|uninstall)|install.*ops.base',cmd,re.I):
   procs.append({'pid':int(p.name),'executable':pathlib.Path(argv[0]).name,'package_names':re.findall(r'[^ /]+(?:\.run|ops_base_install|ops_base_uninstall)',cmd)[:5]})
 except (OSError,ProcessLookupError):pass
metadata=[]
for folder in ['/etc/Ascend','/usr/local/Ascend/cann-9.2.T101/opp','/usr/local/Ascend/cann-9.2.T101/share/info']:
 p=pathlib.Path(folder)
 if not p.exists():continue
 for f in sorted(p.glob('*.info'))[:15]:
  text=f.read_text(errors='replace');selected=[x for x in text.splitlines() if re.search(r'ops.base|version|path|install',x,re.I)]
  if selected:metadata.append({'path':str(f),'lines':[x[:240] for x in selected[:8]]})
o={'status':'READ_ONLY_OPSBASE_STATE','installer_candidates_nonempty':candidates,'current_install_processes':procs,'install_logs':logs,'metadata':metadata,'no_install_or_device_launch':True}
(D/'opsbase-state.json').write_text(json.dumps(o,indent=2));o['installer_candidates_nonempty']=candidates[:5];o['install_logs']=[{'path':x['path'],'recent_ops_base':x['recent_ops_base'][-6:]} for x in logs];o['metadata']=metadata[:2]
s=json.dumps(o,separators=(',',':'));assert len(s.encode())<3800;print(s)
