import pathlib,json,statistics,hashlib
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host188-cann93-v1');state=json.loads((R/'dispatch-state.json').read_text());assert state['status']=='PASS' and [x['B'] for x in state['runs']]==[32,64,128]
rows=[];details=[]
for run in state['runs']:
 out=pathlib.Path(run['output']);report=json.loads((out/'summary.json').read_text());case=report['results'][0];perf=case['dispatch'];ranks=perf['ranks'];tails=[x['kernel_us'][-50:] for x in ranks];maximum=[max(v[i] for v in tails) for i in range(50)];spread=[max(v[i] for v in tails)-min(v[i] for v in tails) for i in range(50)]
 row={'B':run['B'],'correctness':case['correctness'],'pooled_mean_us':run['statistics']['mean_us'],'slowest_rank_mean_us':perf['max_rank_mean_kernel_us'],'mean_iteration_max_rank_us':statistics.mean(maximum),'mean_iteration_rank_duration_spread_us':statistics.mean(spread),'note':'same ordinal iteration duration proxy; not calibrated global completion span'}
 rows.append(row);files=[]
 for folder in [out,out/'case_00000/normal']:
  if folder.exists():
   for p in sorted(folder.rglob('*')):
    if p.is_file() and any(z in p.name.lower() for z in ['clock','trace','kernel','profile','route','input']):files.append({'path':str(p.relative_to(out)),'bytes':p.stat().st_size})
    if len(files)>=25:break
 clock=case.get('clock_alignment',{});details.append({'B':run['B'],'output':str(out),'report_keys':list(report),'case_keys':list(case),'clock_shape':{k:(list(v)[:12] if isinstance(v,dict) else 'list:'+str(len(v)) if isinstance(v,list) else v) for k,v in clock.items()},'files':files})
D=R/'p0-existing-analysis';D.mkdir(exist_ok=True);full={'baseline_revision':state['revision'],'rows':rows,'details':details,'no_new_device_task':True};(D/'existing-evidence.json').write_text(json.dumps(full,indent=2))
seed=pathlib.Path('/root/tilexr-build-validation');available=[p.name for p in sorted(seed.iterdir()) if p.is_dir()][:15] if seed.exists() else []
compact={'status':'P0_EXISTING_EVIDENCE_ANALYZED','rows':rows,'BS32_clock_shape':details[0]['clock_shape'],'BS32_files':details[0]['files'][:5],'tilexr_cache_roots':available[:5],'evidence':str(D/'existing-evidence.json'),'no_new_device_task':True};s=json.dumps(compact,separators=(',',':'))
if len(s.encode())>3500:compact.pop('BS32_clock_shape');s=json.dumps(compact,separators=(',',':'))
assert len(s.encode())<3800;print(s)
