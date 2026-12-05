"""Read completed/stopped core-total evidence and recover saved CSV analysis only; no replay."""
import pathlib,json,datetime,re,contextlib,io,statistics,traceback
R=pathlib.Path('/root/tilexr-build-validation/ep16-direct-first-deepep-input-76f1b450b7c7-host79-v2');D=R/'core-total';s=json.loads((D/'state.json').read_text())
brief={k:s[k] for k in ['status','revision','native_revision','adapt_revision','runtime_revision','runtime_library_sha256','kernel_source_sha256','logical_sha256','exit','post_idle','started_UTC','wall_seconds','error','same_core_records','profiler_csv_count'] if k in s}
brief.update(read_only=True,no_launch_restart_or_signal=True,root=str(R),sample_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat())
brief['saved_occupancy']=[]
for name in ['pre-idle.json','post-idle.json']:
 p=D/name
 if p.exists():
  obj=json.loads(p.read_text());brief['saved_occupancy'].append(dict(name=name,safe_to_use=obj.get('safe_to_use')))
brief['logs']=[]
for name in ['process.stderr','process.stdout','error.txt']:
 p=D/name
 if not p.exists():continue
 lines=p.read_text(errors='replace').splitlines();errors=[x[:300] for x in lines if re.search(r'RuntimeError:|AssertionError:|ValueError:|error:|Error:',x)]
 brief['logs'].append(dict(name=name,bytes=p.stat().st_size,first_errors=errors[:3],tail=[x[:180] for x in lines[-2:]]))
brief['matching_owned_process_pids']=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  cmd=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
  if str(R) in cmd and any(x in cmd for x in ['run_dispatch_ep16.py','ubx_dispatch_hardware_ep16']):brief['matching_owned_process_pids'].append(int(proc.name))
 except OSError:pass
if s['status']=='TILEXR_CORE_TOTAL_CORRECT' and s.get('exit')==0 and s.get('post_idle') is True:
 try:
  with contextlib.redirect_stdout(io.StringIO()):exec(TASKSTATS_SOURCE,globals())
  assert r['pooled']['samples']==800 and r['task_time_op_summary_agree'] is True
  pack=[]
  for rank in range(16):
   rows=[json.loads(line) for line in (D/'output'/('rank'+str(rank))/'rounds.jsonl').read_text().splitlines()]
   assert len(rows)==60 and all(x['verified'] and x['logical_input'] for x in rows)
   ns={int(x['host_pack_all_rounds_ns']) for x in rows};assert len(ns)==1
   pack.append(dict(rank=rank,all_rounds_ns=ns.pop(),verified_rounds=60))
  proof=dict(status='SAVED_CORE_TOTAL_RECOVERED',formal_task_duration=r['pooled'],slowest_rank_mean_us=r['slowest_device_mean_us'],task_time_op_summary_agree=True,stream_task_identity_checked=True,rank_correctness=pack,host_repack_all_rounds_ns=dict(mean=statistics.mean(x['all_rounds_ns'] for x in pack),max=max(x['all_rounds_ns'] for x in pack)),no_device_replay=True)
  (D/'recovered-analysis.json').write_text(json.dumps(proof,indent=2))
  brief.update({k:v for k,v in proof.items() if k!='rank_correctness'});brief['task_duration_evidence']=str(D/'task-duration-summary.json')
 except Exception as error:
  brief['saved_analysis_error']=type(error).__name__+': '+str(error)[:400]
  (D/'recovered-analysis-error.txt').write_text(traceback.format_exc())
print(json.dumps(brief,separators=(',',':')))
