import pathlib,json,os,subprocess
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-host188-v1');D=R/'installed-BS32';opp=pathlib.Path('/usr/local/Ascend/cann-9.2.T101/opp');libs=[]
for dp,dirs,files in os.walk(opp,followlinks=False):
 dirs[:]=[x for x in dirs if x not in ['python','site-packages','__pycache__']]
 for name in files:
  if '.so' in name:libs.append(str(pathlib.Path(dp)/name))
configs=[]
p=opp/'built-in/op_impl/ai_core/tbe/config/ascend950/aic-ascend950-ops-info-math.json'
if p.exists():
 data=json.loads(p.read_text());configs=[{'op':k,'metadata':v} for k,v in data.items() if 'arange' in k.lower()]
alt=pathlib.Path('/usr/local/Ascend/ascend-toolkit_bak');alternate=[]
if alt.exists():
 real=alt.resolve()
 for p in [real/'latest/compiler/version.info',real/'compiler/version.info']: 
  if p.is_file():alternate.append({'path':str(p),'version':p.read_text(errors='replace')[:100]})
 # Do not traverse unrelated homes; only named Ascend toolkit root.
 for p in [real/'latest/opp/built-in/op_impl/ai_core/tbe/op_tiling/lib/linux/x86_64',real/'opp/built-in/op_impl/ai_core/tbe/op_tiling/lib/linux/x86_64']:
  if p.exists():alternate.append({'path':str(p),'files':[x.name for x in p.iterdir()][:12]})
o={'opp_shared_libraries':libs,'Arange_math_config':configs,'alternate_toolkit':alternate,'no_kernel_launch':True};(D/'ophost-inventory.json').write_text(json.dumps(o,indent=2));small={'opp_so_count':len(libs),'ophost_and_tiling':[x for x in libs if any(k in x.lower() for k in ['host','tiling','math'])][:12],'all_names':[pathlib.Path(x).name for x in libs][:18],'Arange_config_keys':[{'op':x['op'],'metadata':str(x['metadata'])[:700]} for x in configs],'alternate':alternate,'no_kernel_launch':True};t=json.dumps(small,separators=(',',':'));assert len(t.encode())<3950;print(t)
