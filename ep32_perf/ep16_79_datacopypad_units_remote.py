import pathlib,json,re
R=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0')
files=['x86_64-linux/asc/impl/basic_api/dav_3510/kernel_operator_data_copy_impl.h','x86_64-linux/asc/impl/basic_api/utils/kernel_check_data_copy_overflow.h','x86_64-linux/asc/impl/basic_api/kernel_operator_data_copy_intf_impl.h','x86_64-linux/asc/include/basic_api/kernel_operator_data_copy_intf.h']
patterns=[r'copy_ubuf_to_gm',r'DataCopyPad.*(?:UB|Gm|Gm)',r'(?:srcStride|blockLen).*(?:32|ONE_BLK|Ceil|ceil|round|ROUND)',r'DataCopyPad\(const GlobalTensor']
records=[]
for name in files:
 lines=(R/name).read_text(errors='replace').splitlines()
 hits=[i for i,line in enumerate(lines) if any(re.search(pattern,line) for pattern in patterns)]
 records.append({'path':name,'matches':[{'line':i+1,'text':lines[i][:230]} for i in hits[:20]]})
saved=pathlib.Path('/root/deepep-build-validation/ep16-datacopypad-target-units-index.json');saved.write_text(json.dumps(records,indent=2))
brief={'root':str(R),'records':[{'path':x['path'],'matches':[{'line':v['line'],'text':v['text'][:180]} for v in x['matches'][:4 if '/dav_3510/' in x['path'] else 3]]} for x in records],'evidence':str(saved),'read_only':True,'no_compile_or_device_launch':True}
t=json.dumps(brief,separators=(',',':'));assert len(t.encode())<3900;print(t)
