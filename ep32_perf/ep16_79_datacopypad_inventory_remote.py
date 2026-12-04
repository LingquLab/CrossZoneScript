import pathlib,subprocess,json,re,os,shutil
R=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');base=R/'x86_64-linux/asc'
if shutil.which('rg'):
 p=subprocess.run(['rg','--files',str(base)],capture_output=True,text=True,timeout=25)
 assert p.returncode==0,'Target header filename search failed';names=p.stdout.splitlines()
else:
 names=[];dirs=0
 for directory,children,entries in os.walk(base,followlinks=False):
  dirs+=1;assert dirs<6000,'Bounded header inventory exceeded directory limit'
  names.extend(str(pathlib.Path(directory)/name) for name in entries if name.endswith(('.h','.hpp')))
files=[x for x in names if any(k in x.lower() for k in ['data_copy','datacopy','struct']) and x.endswith(('.h','.hpp'))]
files.sort(key=lambda x:('data_copy' not in x.lower() and 'datacopy' not in x.lower(),x))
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
brief={'cann_root':str(R),'compiler_version':result['compiler_version'][:240],'files':[str(pathlib.Path(x).relative_to(R)) for x in files if ('data_copy' in x.lower() or 'datacopy' in x.lower()) and ('/dav_3510/' in x or '/basic_api/' in x and '/dav_' not in x)][:12],'header_hits':[{'path':str(pathlib.Path(x['path']).relative_to(R)),'hits':[{'line':v['line'],'text':v['text'][:160]} for v in x['hits'][:2]]} for x in hits[:3]],'read_only':True,'no_compile_or_device_launch':True}
t=json.dumps(brief,separators=(',',':'));assert len(t.encode())<3900;print(t)
