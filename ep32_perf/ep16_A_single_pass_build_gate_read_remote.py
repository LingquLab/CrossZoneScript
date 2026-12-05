"""Read single-pass pre-build gate and failed occupancy gate; no build/replay/native call."""
import datetime,json,pathlib,subprocess,re
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-8bf8c580cd2d-host79-v1');P=pathlib.Path('/root/deepep-build-validation/ep16-A-single-pass-source-8bf8c58-preflight-host79-v1')
s=json.loads((R/'build-result.json').read_text()) if (R/'build-result.json').exists() else {}
result={k:s[k] for k in ['status','revision','native_revision','root','phase','error','first_errors','wheel','wheel_sha256','python','fresh_run_JIT_cache_empty','run_dirty','sdk_build'] if k in s}
result.update(candidate_root_exists=R.exists(),build_receipt_exists=(R/'build-result.json').exists(),wheel_count=len(list((R/'wheels').glob('*.whl'))),read_only=True,no_build_no_native_no_device=True,observed_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat())
receipts=[]
for name in ['pre-build-idle.json','post-build-idle.json']:
 path=P/name
 if not path.exists():receipts.append(dict(name=name,missing=True));continue
 try:value=json.loads(path.read_text())
 except ValueError:value={}
 row=dict(name=name,mtime_UTC=datetime.datetime.fromtimestamp(path.stat().st_mtime,datetime.timezone.utc).isoformat(),safe_to_use=value.get('safe_to_use'),status=value.get('status'),summary=value.get('summary'))
 envs=[]
 for env in value.get('environments',[]):
  envs.append({k:v for k,v in env.items() if k in ['name','status','error','devices']})
 row['environments']=envs;receipts.append(row)
result['saved_occupancy']=receipts
result['build_logs']=[]
for name in ['native-wheel.log','cpu-installed-import.log','build-error.txt']:
 path=R/name
 if path.exists():
  lines=path.read_text(errors='replace').splitlines();result['build_logs'].append(dict(name=name,bytes=path.stat().st_size,first_errors=[x[:250] for x in lines if re.search(r'error:|fatal error:|RuntimeError:|AssertionError:',x)][:3],tail=[x[:250] for x in lines[-2:]]))
checker=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-586caf8b9489-host79-v1')
probe=subprocess.run(['/usr/bin/python3',str(checker/'check_npu_status.py'),str(checker/'env_list.json'),'--wait-timeout','0'],capture_output=True,text=True,timeout=45)
try:current=json.loads(probe.stdout)
except ValueError:current={}
result['current_occupancy']=dict(exit=probe.returncode,safe_to_use=current.get('safe_to_use'),status=current.get('status'),summary=current.get('summary'))
result['matching_candidate_owned_pids']=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  cmd=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
  if str(R) in cmd and any(x in cmd for x in ['test_ep_low_latency.py','setup.py','cmake','ninja','bisheng']):result['matching_candidate_owned_pids'].append(int(proc.name))
 except OSError:pass
text=json.dumps(result,separators=(',',':'))
if len(text.encode())>14000:
 for row in result['saved_occupancy']:row.pop('environments',None)
 text=json.dumps(result,separators=(',',':'))
print(text)
