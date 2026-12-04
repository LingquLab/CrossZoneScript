"""Read only CANN9.3 Cast/Compares count/mask implementation for EP16 flag narrowing."""
import pathlib,json,re,time,hashlib
C=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');A=C/'x86_64-linux/asc';start=time.monotonic();files=[]
for root in [A/'include',A/'impl']:
 for p in root.rglob('*.h'):
  if p.stat().st_size<1000000 and any(x in p.name.lower() for x in ['cast','compare','conversion','precision','mask','reduce']):files.append(p)
records=[];visited=0
for p in sorted(set(files),key=lambda p:('dav_3510' not in str(p),'intf' not in p.name,str(p))):
 if time.monotonic()-start>45:break
 visited+=1;lines=p.read_text(errors='replace').splitlines();hits=[]
 for i,line in enumerate(lines):
  if re.search(r'\b(Cast|Compares|CastImpl|ComparesImpl|CastCheck|CheckCast|CheckCompares)\b|calCount.*(32|64|256)|count.*(align|Align)|counter.?mask|SetMaskCount|SetVectorMask',line):
   hits.append({'line':i+1,'text':line.strip()[:230]})
 if hits:records.append({'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'hits':hits})
D=pathlib.Path('/root/deepep-build-validation/ep16-active-flag-api-host79-v1');D.mkdir(exist_ok=True);(D/'inventory.json').write_text(json.dumps(records,indent=2))
selected=[]
for rec in records:
 if 'dav_3510' in rec['path'] or 'intf' in rec['path'] or 'check' in rec['path']:
  hit=[h for h in rec['hits'] if any(x in h['text'] for x in ['Cast(', 'Compares(', 'CastImpl(', 'ComparesImpl(', 'calCount','SetMaskCount'])]
  if hit:selected.append({'path':rec['path'],'hits':hit[:8]})
r={'status':'READ_ONLY_ACTIVE_FLAG_API_INVENTORY','cann_root':str(C),'compiler_version':(C/'compiler/version.info').read_text()[:150],'visited':visited,'matching_files':len(records),'selected':selected[:16],'evidence':str(D/'inventory.json'),'no_compile_or_device_call':True}
t=json.dumps(r,separators=(',',':'));assert len(t.encode())<16000;print(t)
