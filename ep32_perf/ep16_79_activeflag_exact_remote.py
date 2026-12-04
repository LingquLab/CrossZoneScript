"""Find Basic API LocalTensor Cast/Compares overloads and their3510 implementations."""
import pathlib,json,re,time
C=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');A=C/'x86_64-linux/asc';D=pathlib.Path('/root/deepep-build-validation/ep16-active-flag-api-host79-v1');records=[];start=time.monotonic();scanned=0
for root in [A/'include/basic_api',A/'impl/basic_api']:
 for path in root.rglob('*.h'):
  if time.monotonic()-start>50:break
  if path.stat().st_size>1800000:continue
  scanned+=1;lines=path.read_text(errors='replace').splitlines();hits=[]
  for i,line in enumerate(lines):
   if re.search(r'\b(Cast|Compares|CastImpl|ComparesImpl|CastCompute|ComparesCompute)\s*\(',line) or ('calCount' in line and any(x in path.name.lower() for x in ['conv','cmp','compare','cast'])):
    hits.append({'line':i+1,'lines':lines[max(0,i-2):min(len(lines),i+10)]})
  if hits:records.append({'path':str(path),'hits':hits})
(D/'basic-overloads.json').write_text(json.dumps(records,indent=2));selected=[]
for rec in sorted(records,key=lambda r:('dav_3510' not in r['path'],'intf' not in r['path'],r['path'])):
 for hit in rec['hits']:
  text=' '.join(hit['lines'])
  if any(x in text for x in ['LocalTensor','calCount','uint8_t','uint32_t']):
   selected.append({'path':rec['path'],**hit})
   if len(selected)>=13:break
 if len(selected)>=13:break
r={'status':'READ_ONLY_BASIC_CAST_COMPARES_OVERLOADS','scanned':scanned,'matching_files':len(records),'selected':selected,'evidence':str(D/'basic-overloads.json'),'no_compile_or_device_call':True};t=json.dumps(r,separators=(',',':'));assert len(t.encode())<22000;print(t)
