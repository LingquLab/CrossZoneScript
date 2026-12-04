"""Serialize independent P0-4 builds; inspect receipts instead of replaying partial work."""
import datetime,hashlib,json,pathlib,runpy,subprocess,traceback
DEEP='e7ce3dfa60e3684a58d559e00a235fd7433e68f2';TILE='08449b908978e7fda3d86e8c2781d391110e6b5a'
P=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host79-v1')
D=pathlib.Path('/root/deepep-build-validation/p04-e7ce3df-08449b9-builds-host79-v1')
assert not D.exists(),'Existing P0-4 orchestration receipt; inspect before replay'
for root in [pathlib.Path('/root/deepep-build-validation/ep16-2x8p-'+DEEP[:12]+'-host79-v1'),pathlib.Path('/root/tilexr-build-validation/ep16-deepep-input-'+TILE[:12]+'-host79-v1')]:
 assert not root.exists(),'Existing component build: '+str(root)
D.mkdir();state={'status':'PREPARING','device_launch':False,'deepep_revision':DEEP,'tilexr_revision':TILE,'root':str(D),'started_UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'components':{}}
def save():(D/'state.json').write_text(json.dumps(state,indent=2))
def occupancy(name):
 p=subprocess.run(['/usr/bin/python3',str(P/'check_npu_status.py'),str(P/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135)
 (D/(name+'.json')).write_text(p.stdout);assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Device occupancy busy or unknown: '+name
 state[name]=True;save()
save()
try:
 occupancy('pre-build-idle')
 # Verify the already agreed fixture on CPU before any build, without changing it.
 fixture=pathlib.Path('/root/tilexr-build-validation/ep16-deepep-input-b0406146962c-host79-v1/logical-inputs')
 logical=runpy.run_path('/root/tilexr-build-validation/ep16-deepep-input-b0406146962c-host79-v1/operator-source/dispatch/dispatch-release/tests/hardware/logical_inputs.py')['verify'](fixture)
 assert logical['logical_sha256']=='53c4d760eeed2dcb56bbc94748707b0907dd353539cf262bc428dabc82460de9'
 state['logical_sha256']=logical['logical_sha256'];save()
 for label,code,parameters in [('DeepEP',DEEP_BUILD_SOURCE,{'CANDIDATE_REV':DEEP,'BUNDLE_BYTES':DEEP_BUNDLE,'BUNDLE_SHA':hashlib.sha256(DEEP_BUNDLE).hexdigest()}),('TileXR',TILE_BUILD_SOURCE,{'RESOURCE_MANIFEST':TILE_MANIFEST,'RESOURCE_BYTES':TILE_RESOURCES})]:
  state.update(status='BUILDING',phase=label);save()
  child_source=''.join(key+'='+repr(value)+'\n' for key,value in parameters.items())+code
  child=subprocess.run(['/usr/bin/python3','-'],input=child_source,capture_output=True,text=True,timeout=3000)
  (D/(label+'-result.stdout')).write_text(child.stdout);(D/(label+'-result.stderr')).write_text(child.stderr)
  result=json.loads(child.stdout.splitlines()[-1]) if child.stdout else {'status':'CHILD_FAILED','error':child.stderr[-350:]}
  state['components'][label]=result;save()
  assert child.returncode==0,label+' child stopped: '+str(result.get('error','inspect component logs'))[:350]
  assert result['status']==('WHEEL_BUILT_INSTALLED_CPU_VERIFIED' if label=='DeepEP' else 'BUILT_NO_DEVICE'),label+' failed; no next stage'
 occupancy('post-build-idle');state.update(status='BOTH_BUILT_NO_DISPATCH',phase='complete');save()
except BaseException as error:
 state.update(status='STOPPED',error=type(error).__name__+': '+str(error)[:400]);(D/'error.txt').write_text(traceback.format_exc());save()
brief={k:state[k] for k in ['status','phase','root','device_launch','deepep_revision','tilexr_revision','logical_sha256','pre-build-idle','post-build-idle','error'] if k in state}
brief['components']={name:{k:v for k,v in row.items() if k in ['status','root','revision','wheel_sha256','reference_profile_enabled','ep16_preready_diagnostic','runtime_library_sha256','error','first_errors']} for name,row in state['components'].items()}
print(json.dumps(brief,separators=(',',':')))
if state['status']!='BOTH_BUILT_NO_DISPATCH':raise SystemExit(1)
