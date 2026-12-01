import pathlib,json,re,os,importlib.util,sys,inspect,time
r=pathlib.Path(RUN_ROOT);summary=json.loads((r/'sampler-summary.json').read_text()) if (r/'sampler-summary.json').is_file() else {};guards=[];first_errors=[];addresses=[];fallback=[]
files=[p for p in r.rglob('*') if p.is_file() and p.suffix in ('.log','.jsonl') and p.stat().st_size<32*1024*1024]
for w in summary.get('workers',[]):
 for d in ('/root/ascend/log/debug/plog','/root/ascend/log/run/plog'):
  for p in pathlib.Path(d).glob('plog-'+str(w['pid'])+'_*'):
   if p.is_file() and p.stat().st_mtime>=w['first_seen_wall']-15 and p.stat().st_size<32*1024*1024:files.append(p)
for p in dict.fromkeys(files):
 for line in p.read_text(errors='replace').splitlines():
  if not first_errors and re.search(r'RuntimeError:|AssertionError:|errorStr:|what\(\):|507035',line):first_errors.append({'file':str(p),'text':line[:750]})
  if 'RaSocketInit' in line and len(addresses)<2:addresses.append(line[:450])
  if 'fallback success' in line.lower() and 'rootinfo' in line.lower() and len(fallback)<2:fallback.append(line[:450])
for p in r.rglob('guard-result.json'):
 try:
  v=json.loads(p.read_text());guards.append({k:v.get(k) for k in ('status','exit_code','cleanup_confirmed','samples_acceptable','reason','launcher_started')})
 except ValueError:pass
report=None;p=r/'correctness-result.json'
if p.is_file():
 v=json.loads(p.read_text());cfg=v.get('config',{});results=[]
 for row in v.get('results',[]):
  comparison=row.get('comparison') or {};results.append({'case_id':row.get('case_id'),'route':row.get('route'),'correctness':row.get('correctness'),'backend':row.get('backend'),'tested_operations':row.get('tested_operations'),'config':row.get('config'),'route_sha256':comparison.get('route_sha256'),'seed':comparison.get('seed')})
 report={k:v.get(k) for k in ('status','world_size','case_count','result_count','config')}
 report.update(skip_check=cfg.get('skip_check'),skip_perf_test=cfg.get('skip_perf_test'),seed=cfg.get('seed'),results=results,all_results_explicitly_passed=bool(results) and all(x['correctness']=='passed' for x in results))
cache=('EP_JIT_CACHE_DIR='+str(r/'jit-cache')).encode()
def candidates():
 out=[]
 for p in pathlib.Path('/proc').iterdir():
  if not p.name.isdigit() or int(p.name)==os.getpid():continue
  try:
   if cache in (p/'environ').read_bytes().split(b'\0') and (p/'stat').read_text().rsplit(')',1)[1].split()[0]!='Z':out.append(int(p.name))
  except OSError:pass
 return out
before=candidates();deadline=time.monotonic()+8
while before and time.monotonic()<deadline:
 time.sleep(.2);before=candidates()
after=candidates();unknown=list(after);cleanup_events=[];owner_signatures={'signals':'unchanged guard/coordinator only; reporter sends no signals'}
out={'report':report,'guard_results':guards,'first_errors':first_errors,'provider_socket_addresses':addresses,'rootinfo_native_fallback':fallback,'worker_count':summary.get('worker_count',0),'worker_soft_limits':sorted({w['soft_nofile'] for w in summary.get('workers',[])}),'compiler_commands':summary.get('compiler_commands',[]),'mapped_providers':summary.get('mapped_providers',[]),'cleanup_confirmed_now':not after,'live_before':before,'live_after':after,'unknown_live_not_signaled':unknown,'cleanup_events':cleanup_events,'ownership_signatures':owner_signatures,'QP_GID_verified':False}
(r/'post-result-evidence.json').write_text(json.dumps(out,indent=2));print(json.dumps(out))
