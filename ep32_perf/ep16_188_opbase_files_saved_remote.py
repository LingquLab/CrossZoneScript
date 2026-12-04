import pathlib,json,re
p=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-6b254ec584c3-host188-v1/BS32/opbase-files.json');o=json.loads(p.read_text());rows=[]
for r in o['roots']:
 libs=[f for f in r['files'] if f['path'].endswith('.so') and re.search('base',pathlib.Path(f['path']).name,re.I)]
 rows.append({'root':r['root'],'exists':r['exists'],'matched_files':len(r['files']),'opbase_libraries':[{'path':f['path'],'bytes':f['bytes'],'missing':f.get('missing',[])[:2],'operator_symbols':f.get('operator_symbols',[])[:2]} for f in libs[:3]],'other_names':[pathlib.Path(f['path']).name for f in r['files'] if not f['path'].endswith('.so')][:4]})
s=json.dumps({'status':'READ_SAVED_OPBASE_FILES','roots':rows,'evidence':str(p),'no_scan_or_launch':True},separators=(',',':'));assert len(s.encode())<3400;print(s)
