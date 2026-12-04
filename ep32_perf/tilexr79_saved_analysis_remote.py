"""Read saved same-input profiling evidence; do not launch devices."""
import pathlib,json,csv,collections,statistics
R=pathlib.Path('/root/tilexr-build-validation/ep16-deepep-input-b0406146962c-host79-v1');D=R/'full-stage';s=json.loads((D/'state.json').read_text());assert s['status']=='TILEXR_FULL_STAGE_CORRECT'
p=json.loads((D/'output/same-core-summary.json').read_text());groups=['sender','receiver_lower','receiver_upper','core40'];stages=sorted(set(x['stage'] for x in p['per_group_stage']));index={(x['stage'],x['group']):x for x in p['per_group_stage']}
rows=[[stage]+[round(index[(stage,g)]['assumed_us_mean'],4) if (stage,g) in index else None for g in groups] for stage in stages]
inventory=json.loads((D/'existing-profiler-inventory.json').read_text());schemas=[{'pattern':x['pattern'],'files':x['files'],'columns':x['columns'],'name_counts':x['name_counts'],'sample_rows':x['sample_rows'][:1]} for x in inventory]
r={'status':'SAVED_ANALYSIS_ONLY','logical_sha256':s['logical_sha256'],'phase_columns':['stage']+groups,'phase_mean_assumed_us':rows,'longest_local_duration_counts':p['longest_local_duration_counts'],'profiler_schemas':schemas,'missing_measurements':p['missing_measurements'],'absent_operations':p['absent_operations'],'limits':p['limits'],'evidence':str(D),'no_device_launch':True}
(R/'saved-analysis.json').write_text(json.dumps(r,indent=2));text=json.dumps(r,separators=(',',':'));assert len(text.encode())<12500;print(text)
