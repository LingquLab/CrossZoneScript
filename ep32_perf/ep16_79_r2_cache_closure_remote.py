"""Final narrow read of exact arch guards, copy helpers and available native enums."""
import json,pathlib,re
ROOT=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');A=ROOT/'x86_64-linux/asc';D=pathlib.Path('/root/deepep-build-validation/ep16-r2-cache-api-host79-v1');items=[]
def emit(path,start,end):
 rows=path.read_text(errors='replace').splitlines()
 for i in range(start-1,min(end,len(rows)),8):items.append(dict(path=str(path),line=i+1,lines=rows[i:min(i+8,end,len(rows))]))
for rel,start,end in [('impl/basic_api/utils/kernel_utils_macros.h',245,268),('impl/basic_api/kernel_operator_data_copy_intf_impl.h',1962,2008),('impl/basic_api/kernel_operator_data_copy_intf_impl.h',2118,2125),('impl/basic_api/kernel_operator_data_copy_intf_impl.h',2150,2176),('impl/basic_api/kernel_tensor_impl.h',1342,1353)]:emit(A/rel,start,end)
copy=A/'impl/basic_api/dav_3510/kernel_operator_data_copy_impl.h';rows=copy.read_text().splitlines()
for i,line in enumerate(rows):
 if re.search(r'void DataCopyPad(Gm2UB|UB2GM)Impl',line):emit(copy,max(1,i-1),min(len(rows),i+38))
index=json.loads((D/'inventory.json').read_text())['hits'];native_hits=[x for x in index if 'NOTALLOC_CLEAN' in x['text']]
# Native asc enum names may live in the compiler's intrinsic headers, outside asc/basic_api.
compiler_hits=[]
for base in [ROOT/'compiler/ccec_compiler/lib/clang',ROOT/'compiler/include',ROOT/'include/ascendc']:
 if not base.exists():continue
 for path in base.rglob('*.h'):
  if path.stat().st_size>2000000:continue
  text=path.read_text(errors='replace')
  if 'asc_load_l2_cache_mode' not in text and 'asc_store_l2_cache_mode' not in text:continue
  lines=text.splitlines()
  for i,line in enumerate(lines):
   if re.search(r'asc_load_l2_cache_mode|asc_store_l2_cache_mode|NOTALLOC_CLEAN',line):compiler_hits.append(dict(path=str(path),line=i+1,text=line.strip()))
  if len(compiler_hits)>100:break
(D/'final-closure.json').write_text(json.dumps(dict(excerpts=items,notalloc_inventory=native_hits,native_enum_index=compiler_hits),indent=2))
result=dict(status='READ_ONLY_CACHE_FINAL_CLOSURE',evidence=str(D/'final-closure.json'),excerpts=items,notalloc_inventory=native_hits[:12],native_enum_index=compiler_hits[:24],no_compile_or_device_call=True)
while len(json.dumps(result).encode())>24500 and result['excerpts']:result['excerpts'].pop()
print(json.dumps(result,separators=(',',':')))
