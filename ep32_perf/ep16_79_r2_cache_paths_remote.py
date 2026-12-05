"""Read exact L2 address alteration and DataCopyPad pointer path; no compile/device."""
import json,pathlib,re
ROOT=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');ASC=ROOT/'x86_64-linux/asc';D=pathlib.Path('/root/deepep-build-validation/ep16-r2-cache-api-host79-v1')
all_hits=[];excerpts=[]
def excerpt(path,lines,index,before=1):
 start=max(0,index-before);node=dict(path=str(path),line=start+1,lines=lines[start:start+8])
 if node not in excerpts:excerpts.append(node)
for path in ASC.rglob('*'):
 if not path.is_file() or path.suffix not in ['.h','.hpp']:continue
 lines=path.read_text(errors='replace').splitlines()
 for i,line in enumerate(lines):
  if re.search(r'L2CacheAlter|asc_load_l2_cache_mode|asc_store_l2_cache_mode',line):
   all_hits.append(dict(path=str(path),line=i+1,text=line.strip()));excerpt(path,lines,i)
 if path.name=='kernel_tensor_impl.h':
  for i,line in enumerate(lines):
   if re.search(r'cacheMode_|GlobalTensor<T>::GetPhyAddr|GlobalTensor<T>::SetGlobalBuffer',line):
    all_hits.append(dict(path=str(path),line=i+1,text=line.strip()))
 if path.name=='kernel_tensor.h':
  for i,line in enumerate(lines):
   if 'cacheMode_' in line:excerpt(path,lines,i)
 if path.name=='kernel_operator_data_copy_intf_impl.h':
  for i,line in enumerate(lines):
   if 'DataCopyPad(' not in line:continue
   end=next((j for j in range(i+1,min(i+100,len(lines))) if lines[j].startswith('template <')),min(i+80,len(lines)))
   block='\n'.join(lines[i:end])
   if 'GlobalTensor' in block and 'LocalTensor' in block and 'DataCopyExtParams' in block:
    excerpt(path,lines,i,0)
    for j in range(i,end):
     if any(x in lines[j] for x in ['GetPhyAddr','DataCopyPadGm2Local','DataCopyPadLocal2Gm','DataCopyPadImpl','GetCacheMode','cacheMode']):excerpt(path,lines,j,1)
 if '/dav_3510/' in str(path) and path.name=='kernel_operator_data_copy_impl.h':
  for i,line in enumerate(lines):
   if re.search(r'CopyGmToUbuf|CopyUbufToGm|DataCopyPad|copy_gm_to_ubuf|copy_ubuf_to_gm|cache',line,re.I):
    all_hits.append(dict(path=str(path),line=i+1,text=line.strip()))
(D/'exact-paths.json').write_text(json.dumps(dict(hits=all_hits,excerpts=excerpts),indent=2))
result=dict(status='READ_ONLY_L2_POINTER_PATHS',evidence=str(D/'exact-paths.json'),excerpts=excerpts[:35],dav3510_copy_index=[x for x in all_hits if '/dav_3510/' in x['path'] and 'data_copy' in x['path']][:25],tensor_index=[x for x in all_hits if x['path'].endswith('kernel_tensor_impl.h') and 'L2CacheAlter' not in x['text']][:15],no_compile_or_device_call=True)
while len(json.dumps(result).encode())>24000 and result['excerpts']:result['excerpts'].pop()
print(json.dumps(result,separators=(',',':')))
