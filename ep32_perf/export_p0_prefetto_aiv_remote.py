"""Convert existing 3bcc P0 reports to local-origin per-AIV Chrome Trace JSON.
Pure file I/O: no imports from torch/ACL, no device queries or launches.
"""
import pathlib,json,hashlib,datetime,math,zipfile
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-1038dbb4fdd1-host79-v1')
state=json.loads((R/'diagnostic-counts-state.json').read_text());assert state['status']=='DIAGNOSTIC_CAPTURE_PASS'
O=pathlib.Path(state['output']);folder=O/'case_00000/normal/ll_reference_profile/dispatch'
files=sorted(p for p in folder.glob('rank_*/sample_*.json') if not p.name.endswith('.raw.json'))
assert len(files)==48,'Expected checked16rank x3 captures'
OUT=R/'exports/prefetto-aiv-local-v1';assert not OUT.exists(),'Existing export: inspect instead of overwrite';OUT.mkdir(parents=True)
FORMAT='ep16-fused-early-counts-v4';REV='1038dbb4fdd16412d4bfa51ea93fa0e81d55ed21';PARENT='3bcc45d9a1601d7e46a472120f4a5128f084d2b8'
LIMIT='UNALIGNED: each AIV starts at its own kernel_entry=0. Track offsets/order across AIV/rank are not comparable. Microseconds assume recorded 1GHz; no calibrated cross-core domain. Diagnostic counts/stage clocks and Host input audit perturb execution. Nested stage times overlap. Scalar issue is not DMA completion. Counter snapshots have no per-task timing.'

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def write(path,value):
 path.parent.mkdir(parents=True,exist_ok=True)
 with path.open('x',encoding='utf-8') as f:json.dump(value,f,separators=(',',':'),allow_nan=False)

def convert(report,sample):
 rank=report['rank'];freq=report['frequency_hz'];assert isinstance(freq,(int,float)) and math.isfinite(freq) and freq>0
 events=[dict(ph='M',name='process_name',pid=rank,tid=0,args=dict(name=f'rank {rank:02d} | sample {sample} | AIV-local origins (UNALIGNED)')),dict(ph='M',name='process_sort_index',pid=rank,tid=0,args=dict(sort_index=rank))]
 bycore={c['core']:c for c in report['cores']};assert set(bycore)==set(range(56))
 factor=1e6/freq
 for core,c in sorted(bycore.items()):
  points=c['points'];origin=points['kernel_entry'];end=points['before_finalize'];assert end>=origin>0
  events.extend([dict(ph='M',name='thread_name',pid=rank,tid=core,args=dict(name=f'AIV {core:02d} | {c["role"]} | local t=0')),dict(ph='M',name='thread_sort_index',pid=rank,tid=core,args=dict(sort_index=core))])
  for name,tick in points.items():
   if tick==0:continue
   assert origin<=tick<=end,(rank,core,name)
   events.append(dict(ph='i',s='t',cat='stage_point',name=name,pid=rank,tid=core,ts=(tick-origin)*factor,args=dict(raw_tick=str(tick),relative_ticks=tick-origin,clock_domain=f'rank{rank}/sample{sample}/aiv{core}')))
  snapshot={k:v for k,v in c.items() if k not in ['points','core','role']}
  snapshot.update(rank=rank,sample=sample,core=core,frequency_hz_assumed=freq,local_origin_raw_tick=str(origin),global_last_finish=None,limitations=LIMIT)
  events.append(dict(ph='i',s='t',cat='snapshot',name='Counters, partition and traffic (capture totals)',pid=rank,tid=core,ts=(end-origin)*factor,args=snapshot))
 for stage in report['records']:
  core=stage['core'];origin=bycore[core]['points']['kernel_entry'];first=stage['first_tick'];last=stage['last_tick']
  assert origin<=first<=last<=bycore[core]['points']['before_finalize'],(rank,core,stage['stage'])
  assert stage['total_ticks']==last-first
  events.append(dict(ph='X',cat='same_AIV_stage',name=stage['stage'],pid=rank,tid=core,ts=(first-origin)*factor,dur=(last-first)*factor,args=dict(rank=rank,sample=sample,core=core,role=stage['role'],total_ticks=last-first,raw_first_tick=str(first),raw_last_tick=str(last),assumed_frequency_hz=freq,nested_stages_not_additive=True)))
 return events

provenance=[];combined={i:[] for i in range(3)};identities=set();traces=[];core_count=0
for f in files:
 report=json.loads(f.read_text());rank=report['rank'];sample=int(f.stem.split('_')[-1]);identities.add((rank,sample))
 assert report['format']==FORMAT and report['production_parent']==PARENT and report['global_last_finish'] is None
 assert report['active_aiv']==56 and report['metadata']['correctness']=='passed' and report['counter_tag']==0x45503136524334
 raw_path=f.with_name(f.stem+'.raw.json');raw=json.loads(raw_path.read_text());assert raw['raw']==report['raw'] and len(raw['raw'])==56
 for core,slots in enumerate(raw['raw']):
  assert len(slots)==80 and all(len(x)==8 for x in slots)
  words=[v for row in slots for v in row];assert words[63]==0x45503136524334 and words[50]==rank and words[51]==core and words[53]==56
 events=convert(report,sample);combined[sample].extend(events);core_count+=56
 relative=f'by-rank/rank_{rank:03d}/sample_{sample:04d}.local-aiv.trace.json'
 trace=dict(traceEvents=events,displayTimeUnit='ns',metadata=dict(title=f'3bcc P0 counts v4 rank{rank} sample{sample} (AIV-local, UNALIGNED)',limitations=LIMIT,native_revision=REV,production_parent=PARENT,rank=rank,sample=sample,global_last_finish=None))
 write(OUT/relative,trace);traces.append(dict(path=relative,bytes=(OUT/relative).stat().st_size,sha256=sha(OUT/relative),aiv_tracks=56))
 provenance.append(dict(rank=rank,sample=sample,report=str(f),report_sha256=sha(f),raw=str(raw_path),raw_sha256=sha(raw_path),frequency_hz=report['frequency_hz']))
assert identities=={(r,s) for r in range(16) for s in range(3)} and core_count==2688
for sample,events in combined.items():
 path=OUT/f'sample_{sample:04d}.all-ranks.local-aiv.trace.json'
 write(path,dict(traceEvents=events,displayTimeUnit='ns',metadata=dict(title=f'3bcc P0 sample{sample} all ranks, independent AIV-local origins',limitations=LIMIT,global_last_finish=None,native_revision=REV,production_parent=PARENT)))
 traces.append(dict(path=path.name,bytes=path.stat().st_size,sha256=sha(path),aiv_tracks=896))
readme='''# Existing 3bcc P0 counts v4: Prefetto per-AIV export

Open https://ui.perfetto.dev/ and choose Open trace file. Start with sample_0000.all-ranks.local-aiv.trace.json (16 rank processes, each56 AIV threads). Samples0001/0002 are separate captures. For smaller views use by-rank/rank_NNN/sample_NNNN.local-aiv.trace.json (56 AIV threads).

Each AIV is independently normalized to its own kernel_entry=0. This is a local-duration comparison view, NOT a shared timeline: do not infer cross-core submission skew, global-last, overlap, critical path or causality from horizontal alignment. No cross-AIV flow arrows are created. Do not join samples into continuous execution.

Click X slices for raw relative ticks and assumed frequency. Click stage_point instants for original raw timestamp strings. Click Counters/partition snapshot for receiver task/scan/rescan/chunk/output totals, traffic, receiver nonoverlapping partition and business duration. These are capture totals, NOT per-task timestamps. No separate Direct/FirstHop intervals exist for fused-source in this format. Missing stages are not fabricated. Nested envelope slices cannot be added.

Trace timestamps/durations use the Chrome Trace JSON microsecond convention with recorded frequency conversion (1GHz assumption here); displayTimeUnit only controls presentation. This is not frequency calibration or clock-domain mapping. Diagnostic instrumentation and native-input D2H/Host agree perturb execution; do not compare these absolute durations to formal graph26.5us or extrapolate BS128.

Only existing raw/report files were read. No NPU query/kernel/profile/replay was run. Original evidence remains unchanged. Source identities and hashes are in manifest.json. All trace JSONs were parsed and validated locally after writing.
'''
(OUT/'README.md').write_text(readme,encoding='utf-8')
manifest=dict(status='PREFETTO_AIV_EXPORT_PASS',source_revision=REV,production_parent=PARENT,source_output=str(O),format=FORMAT,source_reports=48,source_raws=48,source_core_records=2688,individual_traces=48,all_rank_traces=3,aiv_tracks_per_individual=56,aiv_tracks_per_all_ranks=896,clock_alignment=False,origins='independent kernel_entry=0 per AIV per capture',global_last_finish=None,limitations=LIMIT,provenance=provenance,traces=traces,exported_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),no_device_call=True)
for row in traces:
 trace=json.loads((OUT/row['path']).read_text());events=trace['traceEvents']
 assert len({(e['pid'],e['tid']) for e in events if e.get('ph')=='M' and e.get('name')=='thread_name'})==row['aiv_tracks']
 assert all(e.get('ts',0)>=0 and e.get('dur',0)>=0 for e in events)
 assert all(e['ph'] in ['M','X','i'] for e in events)
write(OUT/'manifest.json',manifest)
archive=OUT.with_suffix('.zip');assert not archive.exists()
with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
 for path in sorted(OUT.rglob('*')):
  if path.is_file():z.write(path,arcname=str(path.relative_to(OUT.parent)))
brief={k:manifest[k] for k in ['status','source_revision','production_parent','source_reports','source_raws','source_core_records','individual_traces','all_rank_traces','aiv_tracks_per_individual','aiv_tracks_per_all_ranks','clock_alignment','global_last_finish','no_device_call']};brief.update(dict(export_root=str(OUT),readme=str(OUT/'README.md'),manifest=str(OUT/'manifest.json'),start_trace=str(OUT/'sample_0000.all-ranks.local-aiv.trace.json'),archive=str(archive),archive_bytes=archive.stat().st_size,archive_sha256=sha(archive)));print(json.dumps(brief,separators=(',',':')))
