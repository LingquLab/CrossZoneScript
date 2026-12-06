import pathlib,json,os,datetime
Q=pathlib.Path('/root/deepep-build-validation/zero-polish-noprof-seeds12-host79-20261206-attempt2-v1');queue=[];allow=False
for i in [1,2]:
 p=Q/('round-'+str(i))/'group-BS128/dispatch-state.json'
 if p.exists():
  v=json.loads(p.read_text());queue.append(dict(round=i,status=v.get('status'),post_idle=v.get('runs',[{}])[-1].get('post_idle')))
# Both rounds completed, or an actual stopped group explicitly released resources.
if len(queue)==2 and all(v['status']=='PASS' and v['post_idle'] is True for v in queue):allow=True
for p in Q.glob('round-*/group-BS*/dispatch-state.json'):
 v=json.loads(p.read_text())
 if v.get('status')=='STOPPED' and v.get('runs') and v['runs'][-1].get('post_idle') is True:allow=True
# New user-authorized recovery confirmed old requests never executed: both roots absent.
S=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-bb0abb09f743-host79-v1')
if not Q.exists() and not S.exists():allow=True
owned=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
 try:cmd=(proc/'cmdline').read_bytes().replace(bytes([0]),b' ').decode(errors='replace')
 except OSError:continue
 if str(Q) in cmd or 'test_ep_low_latency.py' in cmd or 'polish_noprof_input_audit.py' in cmd:owned.append(int(proc.name))
if not allow or owned:
 print(json.dumps(dict(status='BLOCKED_PRIOR_QUEUE_NO_BUILD',observed_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),source_revision='bb0abb09f743c3778d042455140f078c2ed47e6d',prior_queue=queue,prior_owned_pids=owned,build_started=False,device_launch=False),separators=(',',':')));raise SystemExit(0)
