"""Read definitions/defaults and arch guards only; no native or device invocation."""
import json,pathlib,re
ROOT=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');ASC=ROOT/'x86_64-linux/asc';D=pathlib.Path('/root/deepep-build-validation/ep16-r2-cache-api-host79-v1')
items=[];index=[]
def chunk(path,rows,start,end):
 for i in range(max(0,start),min(len(rows),end),8):items.append(dict(path=str(path),line=i+1,lines=rows[i:min(i+8,end,len(rows))]))
for path in ASC.rglob('*'):
 if not path.is_file() or path.suffix not in ['.h','.hpp']:continue
 rows=path.read_text(errors='replace').splitlines()
 for i,line in enumerate(rows):
  if re.search(r'(L2CacheAlter|ExtractCacheMode|ToCacheModeEnum)\s*\(',line):
   index.append(dict(path=str(path),line=i+1,text=line.strip()))
   if ('inline' in line or ('L2CacheAlter' in line and 'template' in '\n'.join(rows[max(0,i-3):i]))):chunk(path,rows,i-2,i+42)
  if re.search(r'cacheMode_\s*(=|\{)|cacheMode_\(',line):chunk(path,rows,i-2,i+5)
for relative,start,end in [
 ('impl/basic_api/kernel_operator_data_copy_intf_impl.h',1957,1972),
 ('impl/basic_api/kernel_operator_data_copy_intf_impl.h',1996,2029),
 ('impl/basic_api/kernel_operator_data_copy_intf_impl.h',2117,2125),
 ('impl/basic_api/kernel_operator_data_copy_intf_impl.h',2150,2176),
 ('impl/basic_api/kernel_tensor_impl.h',1288,1306),
 ('impl/basic_api/kernel_tensor_impl.h',1341,1354)]:
 path=ASC/relative;chunk(path,path.read_text().splitlines(),start-1,end)
(D/'definitions-defaults.json').write_text(json.dumps(dict(index=index,excerpts=items),indent=2))
# Keep export focused on helper definitions and guards. Everything remains saved.
unique=[];seen=set()
for item in items:
 key=(item['path'],item['line'])
 if key not in seen:unique.append(item);seen.add(key)
result=dict(status='READ_ONLY_CACHE_DEFINITIONS',evidence=str(D/'definitions-defaults.json'),definition_index=index,excerpts=unique,no_compile_or_device_call=True)
while len(json.dumps(result).encode())>25000 and result['excerpts']:result['excerpts'].pop()
print(json.dumps(result,separators=(',',':')))
