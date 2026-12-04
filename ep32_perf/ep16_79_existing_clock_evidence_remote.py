import pathlib,json,csv,collections
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host79-v1');s=json.loads((R/'dispatch-state.json').read_text());run=next(x for x in s['runs'] if x['B']==32);out=pathlib.Path(run['output']);report=json.loads((out/'summary.json').read_text());case=report['results'][0];clock=case['clock_alignment'];replay=clock.get('replay',{});metrics={k:v for k,v in replay.items() if any(t in k for t in ['skew','lateness','overshoot','margin']) and isinstance(v,(float,int))}
files=[]
for name in ['clock_alignment.json','kernel_details.csv','trace_view.json']:
 matches=sorted(out.glob('case_00000/normal/clock_graph/dispatch/rank_000/**/'+name));files += [{'path':str(p),'bytes':p.stat().st_size} for p in matches[:1]]
counts=[]
for f in files:
 if not f['path'].endswith('kernel_details.csv'):continue
 with pathlib.Path(f['path']).open() as stream:
  reader=csv.DictReader(stream);columns=reader.fieldnames;rows=list(reader)
 keys=[x for x in columns if x.lower() in ['name','op name','op_name','kernel name','kernel_name']];key=keys[0] if keys else None
 if key:counts=[{'name':name[:120],'count':count} for name,count in collections.Counter(x[key] for x in rows).most_common(8)]
 else:counts=[{'columns':columns[:15],'rows':len(rows)}]
repeat=pathlib.Path('/root/deepep-build-validation/ep16-bs32-interleaved-5abd-vs-481d-host79-v1/comparison-state.json');comparison=json.loads(repeat.read_text()) if repeat.exists() else {};diag=[]
for folder in [out/'case_00000/normal/ll_reference_profile',out/'case_00000/normal/ll_timer']:
 if folder.exists():diag.append(str(folder))
evidence={'status':'READ_ONLY_FORMAL_PROFILE_BOUNDARIES','baseline_root':str(R),'summary':str(out/'summary.json'),'record_fields':clock.get('record_fields'),'record_stride_bytes':clock.get('record_stride_bytes'),'record_words':clock.get('record_words'),'cores':clock.get('cores'),'clock_replay_metrics_ns':metrics,'raw_artifacts':files,'rank0_kernel_task_counts':counts,'internal_stage_capture_directories':diag,'interleaved_state':{'status':comparison.get('status'),'completed_cases':sum(x.get('status')=='PASS' for x in comparison.get('runs',[])),'current_stage':comparison.get('runs',[{}])[-1].get('stage') if comparison.get('runs') else None},'no_device_task_or_interruption':True};D=R/'p0-existing-analysis';D.mkdir(exist_ok=True);(D/'clock-profile-boundaries.json').write_text(json.dumps(evidence,indent=2));evidence['raw_artifacts']=[dict(x,path=x['path'].replace(str(out)+'/','')) for x in files];text=json.dumps(evidence,separators=(',',':'));assert len(text.encode())<3800;print(text)
