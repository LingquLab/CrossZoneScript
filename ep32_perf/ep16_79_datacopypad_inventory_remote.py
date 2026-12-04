import pathlib,subprocess,json,re
R=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');base=R/'x86_64-linux/asc'
p=subprocess.run(['rg','--files',str(base)],capture_output=True,text=True,timeout=25)
assert p.returncode==0,'Target header filename search failed'
files=[x for x in p.stdout.splitlines() if any(k in x.lower() for k in ['data_copy','datacopy','struct']) and x.endswith(('.h','.hpp'))]
selected=[x for x in files if '/dav_3510/' in x or '/basic_api/' in x or '/utils/' in x]
pattern=r'DataCopyPad\(|srcStride|blockLen|DataCopyExtParams'
hits=[]
for f in selected:
 if len(hits)>=18:break
 text=pathlib.Path(f).read_text(errors='replace').splitlines()
 matches=[i for i,line in enumerate(text) if re.search(pattern,line)]
 if not matches:continue
 if 'dav_' in f and '/dav_3510/' not in f:continue
 snippets=[]
 for i in matches:
  if 'srcStride' in text[i] or 'blockLen' in text[i] or ('DataCopyPad' in text[i] and 'GlobalTensor' in text[i]):
   snippets.append({'line':i+1,'text':text[i][:220]})
  if len(snippets)>=4:break
 if snippets:hits.append({'path':f,'hits':snippets})
result={'cann_root':str(R),'compiler_version':(R/'compiler/version.info').read_text()[:750],'files':files[:65],'header_hits':hits,'read_only':True,'no_compile_or_device_launch':True}
encoded=json.dumps(result,separators=(',',':'));pathlib.Path('/root/deepep-build-validation/ep16-datacopypad-target-header-inventory.json').write_text(json.dumps(result,indent=2))
brief={'cann_root':str(R),'compiler_version':result['compiler_version'],'files':[x for x in files if '/dav_3510/' in x or '/basic_api/' in x and '/dav_' not in x][:28],'header_hits':hits[:5],'read_only':True,'no_compile_or_device_launch':True}
t=json.dumps(brief,separators=(',',':'));assert len(t.encode())<3900;print(t)
