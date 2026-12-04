import pathlib,json,re
R=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');rel='x86_64-linux/asc/impl/basic_api/dav_3510/kernel_operator_data_copy_impl.h';lines=(R/rel).read_text().splitlines()
ranges=[(100,108),(109,117),(118,126)]
excerpts=[{'path':rel,'start_line':a,'lines':lines[a-1:b]} for a,b in ranges]
# Find the padded UB-to-GM callers that select byte lengths.
for i,line in enumerate(lines):
 if 'DataCopyPad' in line and ('UB' in line or 'GM' in line or 'Gm' in line):
  a=max(0,i-1);b=min(len(lines),i+7);excerpts.append({'path':rel,'start_line':a+1,'lines':lines[a:b]})
  if len(excerpts)>=5:break
for name in ['x86_64-linux/asc/include/basic_api/kernel_struct_data_copy.h','x86_64-linux/asc/impl/basic_api/kernel_operator_data_copy_intf_impl.h']:
 p=R/name
 if not p.exists():continue
 ll=p.read_text().splitlines()
 for i,line in enumerate(ll):
  if ('struct DataCopyExtParams' in line) or ('DataCopyPad' in line and ('GlobalTensor<T>& dst' in line or 'GlobalTensor<T> &dst' in line)):
   excerpts.append({'path':name,'start_line':i+1,'lines':ll[i:i+8]});break
result={'root':str(R),'excerpts':excerpts,'read_only':True,'no_compile_or_device_launch':True}
pathlib.Path('/root/deepep-build-validation/ep16-datacopypad-exact-evidence.json').write_text(json.dumps(result,indent=2))
t=json.dumps(result,separators=(',',':'))
while len(t.encode())>=3800 and len(result['excerpts'])>3:
 result['excerpts'].pop();t=json.dumps(result,separators=(',',':'))
assert len(t.encode())<3900;print(t)
