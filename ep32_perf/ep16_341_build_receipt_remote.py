import pathlib,json
R=pathlib.Path('/root/deepep-build-validation/ep16-341e617c46f8-v1');p=R/'build-result.json'
if p.exists():
 s=json.loads(p.read_text());o={k:v for k,v in s.items() if k not in ['submodules','source_dirty_before','source_dirty_after']};o['receipt_exists']=True
else:o={'receipt_exists':False,'source_exists':(R/'source').exists(),'no_npu_launch':True}
print(json.dumps(o,separators=(',',':')))
