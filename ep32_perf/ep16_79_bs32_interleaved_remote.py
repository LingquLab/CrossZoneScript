import pathlib,json,subprocess,os,shlex,shutil,datetime,re,statistics
R=pathlib.Path('/root/deepep-build-validation/ep16-bs32-interleaved-5abd-vs-481d-host79-v1');assert not R.exists(),'Inspect comparison state before any replay';R.mkdir()
versions={'baseline':'5abd8cb157e1e6d23bae6efe269a21da0f7853ee','P2a':'481dfd1d0e2b96e64200019bb415567a7356b52b'};s={'status':'RUNNING','host':'90.90.93.79','versions':versions,'runs':[],'started_UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'no_scheduled_build':True}
def save():(R/'comparison-state.json').write_text(json.dumps(s,indent=2))
def builders():
 rows=[]
 for p in pathlib.Path('/proc').iterdir():
  if not p.name.isdigit():continue
  try:
   comm=(p/'comm').read_text().strip();args=(p/'cmdline').read_bytes().decode(errors='replace').replace(chr(0),' ')
   if comm in ['cc1plus','clang','clang++','bisheng','cmake','ninja','make','gmake'] and '/root/deepep-build-validation/' in args:rows.append({'pid':int(p.name),'name':comm})
  except OSError:pass
 return rows
def prepare(stage,round_id):
 rev=versions[stage];parent=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-'+rev[:12]+'-host79-v1');state=json.loads((parent/'dispatch-state.json').read_text());assert any(x['B']==32 and x['status']=='PASS' for x in state['runs'])
 path=R/stage/('round'+str(round_id));path.mkdir(parents=True);(path/'source').symlink_to(parent/'source',target_is_directory=True);b=json.loads((parent/'build-result.json').read_text());assert b['revision']==rev and b['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED';b.update(root=str(path),native_artifact_root=str(parent),source_reference=str(parent/'source'));(path/'build-result.json').write_text(json.dumps(b,indent=2))
 cache=R/stage/'prompt-jit-cache/packages';cache.mkdir(parents=True,exist_ok=True)
 (path/'environment-installed.sh').write_text('source '+shlex.quote(str(parent/'environment-installed.sh'))+'\nexport EP_JIT_CACHE_DIR='+shlex.quote(str(cache))+'\n')
 for name in ['check_npu_status.py','env_list.json']:shutil.copy2(parent/name,path/name)
 return path,rev
save()
try:
 for round_id in range(3):
  for stage in ['baseline','P2a']:
   before=builders();assert not before,'Known validation build processes active';path,rev=prepare(stage,round_id);entry={'round':round_id,'stage':stage,'revision':rev,'root':str(path),'status':'RUNNING','builders_before':before};s['runs'].append(entry);save()
   code='REPEAT_ROOT='+repr(str(path))+chr(10)+'REPEAT_REV='+repr(rev)+chr(10)+CASE_SOURCE
   p=subprocess.run(['/usr/bin/python3','-'],input=code,capture_output=True,text=True,timeout=1550);(path/'transport.stdout').write_text(p.stdout);(path/'transport.stderr').write_text(p.stderr)
   entry['builders_after']=builders();entry['exit']=p.returncode;state=json.loads((path/'dispatch-state.json').read_text()) if (path/'dispatch-state.json').exists() else {};run=state.get('runs',[{}])[-1];entry.update(status=run.get('status','UNKNOWN'),correctness=run.get('correctness'),statistics=run.get('statistics'),clock=run.get('clock_acceptance'),tail_samples=run.get('tail_samples'),post_idle=run.get('post_idle'),error=run.get('error'));save()
   assert p.returncode==0 and entry['status']=='PASS' and not entry['builders_after'],'Case failed or build contention; stop without replay'
 pairs=[]
 for i in range(3):
  a=s['runs'][i*2]['statistics'];b=s['runs'][i*2+1]['statistics'];pairs.append({'round':i,'baseline_mean_us':a['mean_us'],'P2a_mean_us':b['mean_us'],'mean_delta_us':b['mean_us']-a['mean_us'],'baseline_P99_us':a['p99_us'],'P2a_P99_us':b['p99_us'],'baseline_slowest_rank_mean_us':a['slowest_rank_mean_us'],'P2a_slowest_rank_mean_us':b['slowest_rank_mean_us']})
 s.update(status='PASS',pairs=pairs,mean_pair_delta_us=statistics.mean(x['mean_delta_us'] for x in pairs));save()
except Exception as e:s.update(status='STOPPED',error=type(e).__name__+': '+str(e)[:300]);save()
out={'host':s['host'],'status':s['status'],'root':str(R),'versions':versions,'pairs':s.get('pairs',[]),'mean_pair_delta_us':s.get('mean_pair_delta_us'),'completed_cases':sum(x['status']=='PASS' for x in s['runs']),'error':s.get('error'),'no_scheduled_build':True}
if s['status']=='STOPPED':out['last_case']=s['runs'][-1] if s['runs'] else None
text=json.dumps(out,separators=(',',':'));assert len(text.encode())<3700;print(text)
