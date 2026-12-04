"""Read exact uint8-to-uint32 cast and uint32 comparison tail paths; no device calls."""
import pathlib,json,re
D=pathlib.Path('/root/deepep-build-validation/ep16-active-flag-api-host79-v1');records=json.loads((D/'basic-overloads.json').read_text());selected=[];index=[]
for rec in records:
 p=pathlib.Path(rec['path']);lines=p.read_text(errors='replace').splitlines()
 if 'dav_3510/kernel_operator_vec_cmp_impl.h' in str(p):
  for start in [750,758,766]:selected.append({'path':str(p),'line':start,'lines':lines[start-1:start+7]})
 if any(x in p.name for x in ['conv','cast','precision']):
  hits=[]
  for i,l in enumerate(lines):
   if re.search(r'Cast\(|CastImpl\(|CastLevel|uint8_t.*uint32_t|uint32_t.*uint8_t|calCount|UpdateMask|StoreAlign',l):hits.append({'line':i+1,'text':l.strip()[:200]})
  if hits:index.append({'path':str(p),'hits':hits[:35]})
 if 'intf' in p.name:
  for i,l in enumerate(lines):
   if re.search(r'void (Cast|Compares)\(',l) and 'calCount' in ' '.join(lines[i:i+5]):selected.append({'path':str(p),'line':i+1,'lines':lines[i:i+8]})
(D/'tail-path-index.json').write_text(json.dumps({'selected':selected,'cast_index':index},indent=2));r={'status':'READ_ONLY_TARGET_TAIL_PATHS','selected':selected[:10],'cast_index':index[:12],'evidence':str(D/'tail-path-index.json'),'no_compile_or_device_call':True};t=json.dumps(r,separators=(',',':'));assert len(t.encode())<25000;print(t)
