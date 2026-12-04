import pathlib,json,re,subprocess,shlex
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-host188-v1');D=R/'installed-BS32';logs=[]
for folder in ['/root/ascend/log/debug/plog','/root/ascend/log/plog']:
 p=pathlib.Path(folder)
 if not p.exists():continue
 for f in sorted(p.glob('*2436200*'))[:3]:
  t=f.read_text(errors='replace');lines=t.splitlines();hits=[]
  for i,x in enumerate(lines):
   if re.search(r'Arange|561103|EZ[0-9]|E[0-9]{5}|ERROR|Failed|failed',x):hits.extend(lines[max(0,i-1):i+2])
  (D/(f.name+'.selected.txt')).write_text('\n'.join(dict.fromkeys(hits)));logs.append({'path':str(f),'hits':list(dict.fromkeys(hits))[:18]})
cmd='source '+shlex.quote(str(R/'environment-installed.sh'))+' >/dev/null\n'+"/usr/bin/python3 - <<'EOFPY'\nimport os,json,pathlib\nk=['ASCEND_HOME_PATH','ASCEND_OPP_PATH','ASCEND_AICPU_PATH','LD_LIBRARY_PATH','PATH'];print(json.dumps({x:os.environ.get(x) for x in k}));\nEOFPY"
p=subprocess.run(['bash','--noprofile','--norc','-c',cmd],capture_output=True,text=True,timeout=30);(D/'arange-environment.json').write_text(p.stdout);e=json.loads(p.stdout);e['PATH']=None;e['LD_LIBRARY_PATH']=e.get('LD_LIBRARY_PATH','')[:700]
opp=pathlib.Path(e.get('ASCEND_OPP_PATH') or '/nonexistent');matches=[]
if opp.exists():
 for pat in ['built-in/op_impl/ai_core/tbe/config/*/arange*.json','built-in/op_impl/ai_core/tbe/kernel/*/arange*','built-in/op_api/lib/libopapi.so']:
  matches.extend(str(x) for x in opp.glob(pat))
o={'status':'READ_ONLY_ARANGE_FIRST_ERROR','plog':logs,'active_environment':e,'OPP_exists':opp.exists(),'Arange_OPP_files':matches[:8],'no_kernel_replay':True};(D/'arange-error-evidence.json').write_text(json.dumps(o,indent=2));o['plog']=[{'path':x['path'],'hits':[z[:330] for z in x['hits'][:7]]} for x in logs];t=json.dumps(o,separators=(',',':'));assert len(t.encode())<3950;print(t)
