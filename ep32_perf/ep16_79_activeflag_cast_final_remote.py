"""Extract exact count-mode Cast declaration/dispatch and uint8-to-uint32 macro path."""
import pathlib,json,re
A=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0/x86_64-linux/asc');D=pathlib.Path('/root/deepep-build-validation/ep16-active-flag-api-host79-v1');p=A/'impl/basic_api/dav_3510/kernel_operator_vec_vconv_impl.h';lines=p.read_text().splitlines();hits=[];excerpts=[]
for i,line in enumerate(lines):
 if re.search(r'CastImpl\(|Cast.*Level|CAST.*LEVEL|CAST.*COUNT|CAST.*U8|CAST.*UINT|uint32_t.*uint8_t|uint8_t.*uint32_t',line):
  hits.append({'line':i+1,'text':line.strip()[:220]})
  if 'CastImpl(' in line or ('uint32_t' in line and 'uint8_t' in line):excerpts.append({'line':i+1,'lines':lines[max(0,i-2):i+6]})
r={'status':'READ_ONLY_CAST_COUNT_DISPATCH','path':str(p),'symbols':hits,'excerpts':excerpts[:20],'no_device_call':True};(D/'cast-final-dispatch.json').write_text(json.dumps(r,indent=2));t=json.dumps(r,separators=(',',':'));assert len(t.encode())<18000;print(t)
