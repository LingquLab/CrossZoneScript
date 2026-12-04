import pathlib,json,os,re,subprocess
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-6b254ec584c3-host188-v1');roots=['/usr/local/Ascend/cann-9.2.T101','/home/c00950756/CANN-9.3.0-B070/cann-9.3.0','/home/z30046720/zhengbao1201']
items=[]
for name in roots:
 p=pathlib.Path(name);found=[];n=0
 if p.exists():
  for base,dirs,files in os.walk(p,followlinks=False):
   n+=1
   if n>16000:break
   dirs[:]=[x for x in dirs if x not in ['python','site-packages','include','asc','tools','compiler','kernel','kernels','examples']]
   for f in files:
    if re.search(r'(op.?base|tiling.*base|base.*tiling|libophost)',f,re.I):
     q=pathlib.Path(base)/f;entry={'path':str(q),'bytes':q.stat().st_size}
     if q.suffix=='.so' and re.search(r'base',f,re.I):
      z=subprocess.run(['ldd',str(q)],capture_output=True,text=True,timeout=15);entry['missing']=[x.strip() for x in z.stdout.splitlines() if 'not found' in x]
      z=subprocess.run(['strings',str(q)],capture_output=True,text=True,timeout=15);entry['operator_symbols']=[x[:150] for x in z.stdout.splitlines() if re.search(r'ArangeAiCore|CastAiCore|ArangeTiling|CastTiling',x)][:5]
     found.append(entry)
 items.append({'root':name,'exists':p.exists(),'files':found,'directories_checked':n})
o={'status':'READ_ONLY_OPBASE_FILES','roots':items,'no_change_or_launch':True};(R/'BS32/opbase-files.json').write_text(json.dumps(o,indent=2))
for x in items:
 base=[f for f in x['files'] if re.search(r'base',pathlib.Path(f['path']).name,re.I)];x['files']=base[:6] if base else x['files'][:2]
s=json.dumps(o,separators=(',',':'));assert len(s.encode())<3800;print(s)
