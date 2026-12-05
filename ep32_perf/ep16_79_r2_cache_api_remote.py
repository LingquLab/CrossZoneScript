"""Read-only target CANN L2 hint inventory. No compile, native invocation or device call."""
import datetime,json,pathlib,re,subprocess
ROOT=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');ASC=ROOT/'x86_64-linux/asc'
D=pathlib.Path('/root/deepep-build-validation/ep16-r2-cache-api-host79-v1');D.mkdir(exist_ok=True)
query=subprocess.run(['rg','-n','--glob','*.h','--glob','*.hpp','SetL2CacheHint|GetL2CacheHint|enum class CacheMode|enum CacheMode|NOTALLOC_CLEAN',str(ASC)],capture_output=True,text=True,timeout=40)
assert query.returncode in [0,1]
hits=[]
for line in query.stdout.splitlines():
 path,num,text=line.split(':',2);hits.append(dict(path=path,line=int(num),text=text.strip()))
(D/'inventory.json').write_text(json.dumps(dict(cann_root=str(ROOT),hits=hits),indent=2))
# Export API definitions plus the actual basic-api data-copy hint readers.
chosen=[]
for hit in hits:
 path=hit['path'];text=hit['text']
 if ('basic_api' in path and any(x in text for x in ['SetL2CacheHint','GetL2CacheHint','enum class CacheMode','enum CacheMode'])):
  chosen.append(hit)
selected=[]
for hit in chosen[:20]:
 lines=pathlib.Path(hit['path']).read_text(errors='replace').splitlines();index=hit['line']-1;start=max(0,index-1)
 selected.append(dict(path=hit['path'],line=start+1,lines=lines[start:start+8]))
files=sorted({x['path'] for x in hits});dav=[]
for path in files:
 if '/dav_3510/' in path and 'data_copy' in path:
  rows=pathlib.Path(path).read_text(errors='replace').splitlines()
  for i,line in enumerate(rows):
   if re.search(r'NOTALLOC_CLEAN|CacheMode|cacheMode|cacheHint|cacheMode_|l2Cache',line):dav.append(dict(path=path,line=i+1,text=line.strip()))
(D/'dav3510-cache-lines.json').write_text(json.dumps(dav,indent=2))
result=dict(status='READ_ONLY_CACHE_API_INVENTORY',sample_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),cann_root=str(ROOT),version=(ROOT/'compiler/version.info').read_text()[:130],matching_files=len(files),matching_lines=len(hits),api_hint_hits=len(chosen),excerpts=selected,dav3510_cache_lines=dav[:15],evidence=str(D),no_compile_or_device_call=True)
while len(json.dumps(result).encode())>16000 and result['excerpts']:result['excerpts'].pop()
print(json.dumps(result,separators=(',',':')))
