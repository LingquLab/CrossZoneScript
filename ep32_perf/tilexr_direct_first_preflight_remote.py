"""Prepare new TileXR study identity from existing artifacts; occupancy read only."""
import datetime,hashlib,json,pathlib,runpy,subprocess
R=pathlib.Path('/root/tilexr-build-validation/ep16-deepep-input-b0406146962c-host79-v1');b=json.loads((R/'build-result.json').read_text());pins=b['resource_manifest']
expected={'runtime_revision':'0797410beab1da40800611affc9c512cd42525ba','spdlog_revision':'d5275e3343c4dca4feb9fa772199181509f2a657','picojson_revision':'25fc213cca61ea22b3c2e4db8def9927562ba5f7'}
assert all(pins[k]==v for k,v in expected.items()),'Existing dependency lock mismatch'
source=pathlib.Path(b['operator_source']);helper=source/'tests/hardware/logical_inputs.py'
assert hashlib.sha256(helper.read_bytes()).hexdigest()=='766807acb00599b7c71f3acb53354b54f9aff9742a4c698ffab62e20272a4d51'
logical=runpy.run_path(str(helper))['verify'](R/'logical-inputs');assert logical['logical_sha256']=='53c4d760eeed2dcb56bbc94748707b0907dd353539cf262bc428dabc82460de9'
P=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-481dfd1d0e2b-host79-v1')
p=subprocess.run(['/usr/bin/python3',str(P/'check_npu_status.py'),str(P/'env_list.json'),'--wait-timeout','0'],capture_output=True,text=True,timeout=45)
try:occupancy=json.loads(p.stdout)
except ValueError:occupancy={}
owned=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  cmd=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
  if ('direct-first' in cmd and 'tilexr' in cmd.lower()) or (str(R) in cmd and any(x in cmd for x in ['ubx_dispatch_hardware_ep16','run_dispatch_ep16.py'])):owned.append(int(proc.name))
 except OSError:pass
result=dict(status='PREPARED_WAIT_ADAPT_PIN' if p.returncode==0 and occupancy.get('safe_to_use') else 'PREPARED_OCCUPANCY_NOT_IDLE',observed_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),native_revision='6a8a60f956099bed9546877b10b69b87fd857a35',adapt_revision=None,branch='codex/ep16-2x8p-direct-first-bench',dependency_pins=expected,logical_sha256=logical['logical_sha256'],dataset=str(R/'logical-inputs'),old_runtime_library_sha256=b.get('runtime_library_sha256'),safe_to_use=occupancy.get('safe_to_use'),occupancy_probe_exit=p.returncode,matching_study_owned_pids=owned,read_only=True,no_build_no_dispatch=True,limits='Occupancy only, not SetDevice health. Await fixed adaptation pin; old P04/R1/R2 remain paused. Keep original4096B output ABI.')
print(json.dumps(result,separators=(',',':')))
