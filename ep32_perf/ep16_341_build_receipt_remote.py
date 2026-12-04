import pathlib,json
R=pathlib.Path('/root/deepep-build-validation/ep16-341e617c46f8-v1');p=R/'build-result.json'
if p.exists():
 s=json.loads(p.read_text());o={k:v for k,v in s.items() if k not in ['submodules','source_dirty_before','source_dirty_after']};o['receipt_exists']=True
else:o={'receipt_exists':False,'source_exists':(R/'source').exists(),'no_npu_launch':True}
Q=pathlib.Path('/root/tilexr-build-validation/mxfp8-nopack-380776eb914b-v1');q=json.loads((Q/'result.json').read_text())
o={'ep16':o,'old_nopack':{'sha':q['sha'],'status':q['status'],'stage':q.get('stage'),'experiment_launched':q['experiment_launched'],'runs':[{'stage':x['stage'],'exit':x['exit'],'correctness_passed':x['correctness_passed'],'post_idle_exit':q.get('post-'+x['stage']+'_exit')} for x in q.get('runs',[])],'cases':[[x['kind'],x['window_assumed_us_median']] for x in q.get('cases',[])],'no_replay':True},'read_only':True,'no_new_probe_or_launch':True}
print(json.dumps(o,separators=(',',':')))
