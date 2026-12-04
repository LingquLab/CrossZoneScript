import pathlib,json
R=pathlib.Path('/root/tilexr-build-validation/mxfp8-bidir-5401975a34ed-v1');s=json.loads((R/'result.json').read_text());runs=[]
for x in s.get('runs',[]):
 n=x.get('aiv_per_rank');p=R/('n'+str(n));tail=(p/'process.stderr').read_text(errors='replace')[-1300:] if (p/'process.stderr').exists() else ''
 runs.append({k:v for k,v in x.items() if k in ['aiv_per_rank','status','exit','wall_seconds','correctness_passed','raw_rows']});runs[-1]['stderr_tail']=tail
out={k:s.get(k) for k in ['sha','status','stage','experiment_launched','assembly_review_passed','error','first_errors','pre-8_exit','post-8_exit','pre-16_exit','post-16_exit','pre-32_exit','post-32_exit']};out['runs']=runs;out['no_replay']=True
print(json.dumps(out,separators=(',',':')))
