"""Read count-mode Cast tail predicate and helper calls, plus matching helper count-mask lines."""
import pathlib,json,re
A=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0/x86_64-linux/asc/impl/basic_api/dav_3510');p=A/'kernel_operator_vec_vconv_impl.h';lines=p.read_text().splitlines();out=[]
for i in range(1436,1540):
 if any(x in lines[i] for x in ['calCount','CastLevel','CastImpl','Vconv','CastParam','CastTrait','RegCast','Level2','CastVec','CastCommon']):out.append({'line':i+1,'lines':lines[max(0,i-1):i+5]})
helpers=[]
for i,line in enumerate(lines):
 if 'calCount' in line and i<1436:
  helpers.append({'line':i+1,'lines':lines[max(0,i-2):i+6]})
r={'status':'READ_ONLY_CAST_COUNT_TAIL_CHAIN','path':str(p),'dispatch':out,'count_helpers':helpers[:20],'no_device_call':True};D=pathlib.Path('/root/deepep-build-validation/ep16-active-flag-api-host79-v1');(D/'cast-count-chain.json').write_text(json.dumps(r,indent=2));print(json.dumps(r,separators=(',',':')))
