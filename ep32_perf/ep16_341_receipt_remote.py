import pathlib,json
R=pathlib.Path('/root/deepep-build-validation/ep16-341e617c46f8-v1');s=json.loads((R/'preflight.json').read_text())
s['health']=[{'device':x['device'],'exit':x['exit'],'text':x['text'][-40:]} for x in s['health']]
s['sdk']=[{k:v for k,v in x.items() if k!='build'} for x in s['sdk']]
s['python']=[{'requested':x['requested'],'exit':x['exit'],'info':{k:v for k,v in x['info'].items() if k!='torch_path'} if isinstance(x['info'],dict) else x['info'][-120:]} for x in s['python']]
print(json.dumps(s,separators=(',',':')))
