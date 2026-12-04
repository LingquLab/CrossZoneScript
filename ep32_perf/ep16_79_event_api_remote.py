"""Bounded read-only CANN9.3 event API/capacity source evidence, no device calls."""
import pathlib,json,os,re,time,hashlib,datetime
C=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');A=C/'x86_64-linux/asc';start=time.monotonic();matches=[];scanned=0
pattern=re.compile(r'MTE2_MTE3|MTE3_MTE2|EVENT_ID_MAX|MAX_EVENT_ID|MAX_EVENT_NUM|AllocEventID|eventPool_|eventIdPool|eventIDPool|eventPool\[')
files=sorted(set(p for root in [A/'include',A/'impl'] for p in root.rglob('*') if p.is_file() and p.suffix in ['.h','.hpp'] and p.stat().st_size<1000000),key=lambda p:(not any(x in p.name.lower() for x in ['pipe','event','struct','utils','common']),str(p)))
for p in files:
 if scanned>=6000 or time.monotonic()-start>50:break
 scanned+=1;lines=p.read_text(errors='replace').splitlines();hits=[]
 for i,line in enumerate(lines):
  if pattern.search(line):hits.append({'line':i+1,'text':line.strip()[:220],'excerpt':lines[max(0,i-2):i+3]})
 if hits:matches.append({'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'hits':hits})
D=pathlib.Path('/root/deepep-build-validation/ep16-event-api-28d037d-host79-v1');D.mkdir(exist_ok=True);(D/'all-matches.json').write_text(json.dumps(matches,indent=2))
selected=[]
for m in matches:
 for hit in m['hits']:
  text=hit['text']
  if ('MTE2_MTE3' in text or 'MTE3_MTE2' in text or re.search(r'constexpr|const |enum |AllocEventID|eventPool_',text)) and len(selected)<20:selected.append({'path':m['path'],'line':hit['line'],'text':text})
r={'status':'READ_ONLY_TARGET_EVENT_HEADERS','sample_UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'cann_root':str(C),'compiler_version':(C/'compiler/version.info').read_text()[:250],'scanned_headers':scanned,'matching_files':len(matches),'selected_hits':selected,'evidence':str(D/'all-matches.json'),'no_device_launch':True,'no_compile_or_system_change':True}
t=json.dumps(r,separators=(',',':'));assert len(t.encode())<11000;print(t)
