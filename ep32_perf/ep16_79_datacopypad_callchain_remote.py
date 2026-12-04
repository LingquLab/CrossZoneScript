import pathlib,json,re
R=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');names=['x86_64-linux/asc/impl/basic_api/dav_3510/kernel_operator_data_copy_impl.h','x86_64-linux/asc/impl/basic_api/kernel_operator_data_copy_intf_impl.h','x86_64-linux/asc/include/basic_api/kernel_operator_data_copy_intf.h'];items=[]
for name in names:
 lines=(R/name).read_text().splitlines()
 if '/dav_3510/' in name:
  for i,line in enumerate(lines):
   if 'CopyUbufToGmAlignV2' in line and i>125:items.append({'path':name,'start_line':max(0,i-3)+1,'lines':lines[max(0,i-3):i+5]})
 else:
  for i,line in enumerate(lines):
   if 'DataCopyPad' not in line:continue
   block='\n'.join(lines[i:i+15])
   if 'GlobalTensor' in block and 'LocalTensor' in block and block.find('GlobalTensor')<block.find('LocalTensor'):
    items.append({'path':name,'start_line':i+1,'lines':lines[i:i+8]})
result={'root':str(R),'excerpts':items,'read_only':True,'no_compile_or_device_launch':True}
pathlib.Path('/root/deepep-build-validation/ep16-datacopypad-callchain-evidence.json').write_text(json.dumps(result,indent=2))
while len(json.dumps(result,separators=(',',':')).encode())>3800 and len(result['excerpts'])>1:result['excerpts'].pop()
t=json.dumps(result,separators=(',',':'));assert len(t.encode())<3900;print(t)
