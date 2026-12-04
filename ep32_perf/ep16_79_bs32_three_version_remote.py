import pathlib,json,subprocess,os,shlex,shutil,datetime,re,statistics
R=pathlib.Path('/root/deepep-build-validation/ep16-bs32-three-version-host79-v1');assert not R.exists(),'Inspect comparison state before any replay'
OLD=pathlib.Path('/root/deepep-build-validation/ep16-bs32-interleaved-5abd-vs-481d-host79-v1/comparison-state.json');assert OLD.exists() and json.loads(OLD.read_text())['status'] in ['PASS','STOPPED_AT_BOUNDARY'] and all(x['status']=='PASS' for x in json.loads(OLD.read_text())['runs']),'Previous comparison active or failed; do not advance'
R.mkdir()
versions={'P1b':'a5f503586a75c9205725350082a8b79f86328e3e','baseline':'5abd8cb157e1e6d23bae6efe269a21da0f7853ee','P2a':'481dfd1d0e2b96e64200019bb415567a7356b52b'};s={'status':'RUNNING','host':'90.90.93.79','versions':versions,'runs':[],'started_UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'no_scheduled_build':True}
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
 identity=R/stage/'route-identity.json'
 if not identity.exists():
  route_code="import runpy,pathlib,json,hashlib,torch,torch_npu;h=runpy.run_path("+repr(str(parent/'source/tests/elastic/test_ep_low_latency.py'))+");root=pathlib.Path("+repr(str(R/stage))+ ");rows=[];assert not torch.npu.is_initialized();"+chr(10)+"for seed in range(3):"+chr(10)+" routes=h['make_routes'](16,32,8,384,seed,'normal');raw=json.dumps(routes,separators=(',',':')).encode();(root/('route-seed'+str(seed)+'.json')).write_bytes(raw);rows.append({'seed':seed,'sha256':hashlib.sha256(raw).hexdigest(),'rank_sha256':[hashlib.sha256(json.dumps(x,separators=(',',':')).encode()).hexdigest() for x in routes]})"+chr(10)+"assert not torch.npu.is_initialized();print(json.dumps({'scope':'declared measurement seed0; correctness seeds0,1,2; pinned test generator','routes':rows}))"
  command='source '+shlex.quote(str(parent/'environment-installed.sh'))+' >/dev/null'+chr(10)+'exec '+shlex.join([b['python'],'-c',route_code]);p=subprocess.run(['bash','--noprofile','--norc','-c',command],capture_output=True,text=True,timeout=60);(path/'route-identity.stderr').write_text(p.stderr);assert p.returncode==0,'CPU route fingerprint failed';obj=json.loads(p.stdout.splitlines()[-1]);identity.write_text(json.dumps(obj,indent=2))
 identities=[x['sha256'] for x in json.loads(identity.read_text())['routes']]
 if s.get('route_sha256'):assert identities==s['route_sha256'],'Route generators differ'
 else:s['route_sha256']=identities
 (path/'provenance.json').write_text(json.dumps({'revision':rev,'wheel_sha256':b['wheel_sha256'],'installed_python':b['python'],'artifact_root':str(parent),'jit_cache':str(cache),'route_sha256':identities,'test_script_sha256':__import__('hashlib').sha256((parent/'source/tests/elastic/test_ep_low_latency.py').read_bytes()).hexdigest()},indent=2))
 return path,rev
save()
try:
 for round_id,order in enumerate([['baseline','P1b','P2a'],['P1b','P2a','baseline'],['P2a','baseline','P1b']]):
  for stage in order:
   before=builders();assert not before,'Known validation build processes active';path,rev=prepare(stage,round_id);entry={'round':round_id,'stage':stage,'revision':rev,'root':str(path),'status':'RUNNING','builders_before':before};s['runs'].append(entry);save()
   code='REPEAT_ROOT='+repr(str(path))+chr(10)+'REPEAT_REV='+repr(rev)+chr(10)+CASE_SOURCE
   p=subprocess.run(['/usr/bin/python3','-'],input=code,capture_output=True,text=True,timeout=1550);(path/'transport.stdout').write_text(p.stdout);(path/'transport.stderr').write_text(p.stderr)
   entry['builders_after']=builders();entry['exit']=p.returncode;state=json.loads((path/'dispatch-state.json').read_text()) if (path/'dispatch-state.json').exists() else {};run=state.get('runs',[{}])[-1];entry.update(wheel_sha256=json.loads((path/'build-result.json').read_text())['wheel_sha256'],route_sha256=s['route_sha256'],status=run.get('status','UNKNOWN'),correctness=run.get('correctness'),statistics=run.get('statistics'),clock=run.get('clock_acceptance'),tail_samples=run.get('tail_samples'),post_idle=run.get('post_idle'),error=run.get('error'));save()
   assert p.returncode==0 and entry['status']=='PASS' and not entry['builders_after'],'Case failed or build contention; stop without replay'
 rows=[];metrics=['mean_us','p99_us','slowest_rank_mean_us'];deltas=[]
 for round_id in range(3):
  group={x['stage']:x['statistics'] for x in s['runs'] if x['round']==round_id}
  for stage in ['baseline','P1b','P2a']:rows.append({'round':round_id,'stage':stage,**{k:group[stage][k] for k in metrics}})
  for label,left,right in [('P1b-minus-baseline','P1b','baseline'),('P2a-minus-P1b','P2a','P1b'),('P2a-minus-baseline','P2a','baseline')]:deltas.append({'round':round_id,'comparison':label,**{k:group[left][k]-group[right][k] for k in metrics}})
 variation={stage:{k:{'min':min(x[k] for x in rows if x['stage']==stage),'max':max(x[k] for x in rows if x['stage']==stage),'mean':statistics.mean(x[k] for x in rows if x['stage']==stage)} for k in metrics} for stage in versions}
 s.update(status='PASS',rows=rows,deltas=deltas,across_batch=variation);save()

except Exception as e:s.update(status='STOPPED',error=type(e).__name__+': '+str(e)[:300]);save()
out={'host':s['host'],'status':s['status'],'root':str(R),'versions':versions,'rows':s.get('rows',[]),'completed_cases':sum(x['status']=='PASS' for x in s['runs']),'error':s.get('error'),'no_scheduled_build':True,'full_deltas_variation_provenance_in':str(R/'comparison-state.json')}
if s['status']=='STOPPED':out['last_case']={k:v for k,v in s['runs'][-1].items() if k not in ['clock','statistics']} if s['runs'] else None
text=json.dumps(out,separators=(',',':'));assert len(text.encode())<3700;print(text)
