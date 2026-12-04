"""Read the precise3510 Basic Cast count implementation and dispatch includes."""
import pathlib,json,re
C=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0/x86_64-linux/asc');D=pathlib.Path('/root/deepep-build-validation/ep16-active-flag-api-host79-v1');paths=[C/'impl/basic_api/kernel_operator_vec_vconv_intf_impl.h',C/'impl/basic_api/dav_3510/kernel_operator_vec_vconv_impl.h',C/'impl/basic_api/reg_compute/dav_3510/kernel_reg_compute_vec_vconv_impl.h'];excerpts=[];indices=[]
for p in paths:
 assert p.exists(),str(p);lines=p.read_text(errors='replace').splitlines();hits=[]
 for i,line in enumerate(lines):
  if re.search(r'uint8_t|uint32_t|CastImpl|count|Count|UpdateMask|StoreAlign|include.*vconv',line):hits.append({'line':i+1,'text':line.strip()[:210]})
 indices.append({'path':str(p),'line_count':len(lines),'hits':hits[:65]})
 if p.name=='kernel_operator_vec_vconv_intf_impl.h':starts=[169,180,194,202]
 elif '/reg_compute/' in str(p):starts=[35,90]
 else:starts=[1,18,30]
 for start in starts:excerpts.append({'path':str(p),'line':start,'lines':lines[start-1:start+7]})
r={'status':'READ_ONLY_CAST_COUNT_BODY_INDEX','excerpts':excerpts,'indices':indices,'evidence':str(D/'cast-count-body-index.json'),'no_compile_or_device_call':True};(D/'cast-count-body-index.json').write_text(json.dumps(r,indent=2));t=json.dumps(r,separators=(',',':'));assert len(t.encode())<24000;print(t)
