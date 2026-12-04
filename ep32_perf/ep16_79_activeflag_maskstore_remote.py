"""Read final exact uint8 widening loop predicate/store and comparison uint32 mask write."""
import pathlib,json
A=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0/x86_64-linux/asc/impl/basic_api/dav_3510');rows=[]
for name,starts in [('kernel_operator_vec_vconv_impl.h',[357,365,373,381]),('kernel_operator_vec_cmp_impl.h',[722,750,758,766])]:
 p=A/name;lines=p.read_text().splitlines()
 for n in starts:rows.append({'path':str(p),'line':n,'lines':lines[n-1:n+7]})
D=pathlib.Path('/root/deepep-build-validation/ep16-active-flag-api-host79-v1');r={'status':'READ_ONLY_ACTIVE_MASK_STORE','excerpts':rows,'no_compile_or_device_call':True};(D/'active-mask-store.json').write_text(json.dumps(r,indent=2));print(json.dumps(r,separators=(',',':')))
