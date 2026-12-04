"""Read saved P04 v3 failure evidence only. Never invoke native/device/occupancy probes."""
import datetime,json,pathlib,re
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-e7ce3dfa60e3-host79-v1/P04-v3-0974310bfe7c-argvfix-v1');D=R/'P04-normal';O=D/'output'
s=json.loads((D/'state.json').read_text())
brief={k:s[k] for k in ['status','revision','runner_revision','wheel_sha256','sampling_protocol','device_launch','process_started','dispatch_task_count','cpu_argv_validation','started_UTC','exit','post_idle','wall_seconds','error','first_errors'] if k in s}
brief.update(read_only=True,no_launch_restart_or_signal=True,root=str(R),sample_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat())
brief['saved_files']={pattern:len(list(O.glob(pattern))) for pattern in ['normal/warmup_*/rank_*/diagnostic.json','normal/round_*/rank_*/diagnostic.json','normal/round_*/rank_*/clock_alignment.json','normal/round_*/rank_*/samples.json','normal/round_*/rank_*/**/kernel_details.csv']}
brief['cpu_argv_files']={name:(D/name).exists() for name in ['cpu-argv-validation.stdout','cpu-argv-validation.stderr']}
brief['summary_exists']=(O/'summary.json').exists()
logs=[]
for name in ['process.stderr','process.stdout','error.txt']:
 p=D/name
 if not p.exists():continue
 lines=p.read_text(errors='replace').splitlines()
 errors=[x[:450] for x in lines if re.search(r'RuntimeError:|AssertionError:|ValueError:|TypeError:|AttributeError:|Error:|unrecognized arguments',x)]
 logs.append(dict(name=name,bytes=p.stat().st_size,first_errors=errors[:4],tail=[x[:250] for x in lines[-3:]]))
brief['logs']=logs
brief['saved_occupancy']=[]
for name in ['pre-idle.json','post-idle.json']:
 p=D/name
 if p.exists():
  value=json.loads(p.read_text());brief['saved_occupancy'].append(dict(name=name,safe_to_use=value.get('safe_to_use'),mtime_UTC=datetime.datetime.fromtimestamp(p.stat().st_mtime,datetime.timezone.utc).isoformat()))
brief['matching_owned_process_pids']=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  cmd=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
  if str(R) in cmd and 'test_ep16_preready_diagnostic.py' in cmd:brief['matching_owned_process_pids'].append(int(proc.name))
 except OSError:pass
brief['clock_evidence']=[]
for p in sorted(O.glob('normal/round_*/rank_*/clock_alignment.json'))[:2]:
 value=json.loads(p.read_text());summary=value.get('summary',{})
 brief['clock_evidence'].append(dict(path=str(p),schema=summary.get('schema'),accuracy_status=summary.get('accuracy_status'),release_skew_max_ns=summary.get('release_skew_max_ns'),local_release_count=len(value.get('local_release_cycles',[]))))
print(json.dumps(brief,separators=(',',':')))
