import pathlib,json
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-host188-v1');rows=json.loads((R/'installed-BS32/toolkit-ops-full.json').read_text());o=[]
for x in rows:
 o.append({'root':x['root'],'entries':[z['name'] for z in x['entries']],'versions':[{'path':v['path'],'text':v['text'][:120]} for v in x['versions'][:4]],'operator_file_count':len(x['operator_files']),'tiling_paths':[v['path'] for v in x['operator_files'] if 'tiling' in v['path'].lower()][:5],'Arange_paths':[v['path'] for v in x['operator_files'] if 'arange' in v['path'].lower()][:3]})
print(json.dumps({'saved_operator_inventory':o,'no_new_scan_or_kernel':True},separators=(',',':')))
