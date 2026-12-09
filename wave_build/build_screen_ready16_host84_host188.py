"""Parallel host84 recovery and host188 Ready16 build, graph acceptance, same-host MEM A/B."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
overlay=json.loads((HERE/'ready16-sdk-w16-source-overlay.json').read_text())
COMMON='MANIFEST='+repr(json.loads((HERE/'ready16-wave-granularity-profile-manifest.json').read_text()))+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+(HERE/'gate0_process_observer.py').read_text()+'\n'
REMOTE=(HERE/'screen_ready16_two_hosts_remote.py').read_text()
def run(host):
 suffix=host.rsplit('.',1)[1]
 build='/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1' if suffix=='84' else '/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-host188-build-v1'
 baseline='/root/deepep-build-validation/ep16-native-clos-c10a407-host84-build-v1' if suffix=='84' else '/root/deepep-build-validation/ep16-gate0-baseline-p3-host188-bs256-v1/baseline-build'
 try:
  ssh=find_ssh(host)
  if suffix=='188':
   meta=dict(host=host,root=build,old='/root/deepep-build-validation/ep16-gate0-baseline-p3-host188-bs256-v1/p3-build')
   code='BUILD='+repr(meta)+'\nOVERLAY='+repr(overlay)+'\n'+(HERE/'prepare_gate0_p3_host188_remote.py').read_text()
   q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=2400)
   Path('ready16-host188-build.stdout.log').write_text(q.stdout);Path('ready16-host188-build.stderr.log').write_text(q.stderr)
   evidence=json.loads(q.stdout)
   if q.returncode or evidence['status']!='PREPARED':return dict(host=host,status='BUILD_FAILED',phase=evidence.get('phase'),checks=evidence.get('checks'))
  code='HOST='+repr(host)+'\nBUILD_ROOT='+repr(build)+'\nBASELINE_ROOT='+repr(baseline)+'\n'+COMMON+REMOTE
  compile(code,'ready16-host-'+suffix,'exec')
  q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=6500)
  Path('ready16-host'+suffix+'-tests.stdout.log').write_text(q.stdout);Path('ready16-host'+suffix+'-tests.stderr.log').write_text(q.stderr)
  evidence=json.loads(q.stdout)
  # Full receipt remains green-local; only per-host comparable results leave the host.
  result={k:evidence.get(k) for k in ('host','status','revision','completed','planned','phase','error_type','error') if evidence.get(k) is not None}
  result['cases']=[{k:case.get(k) for k in ('bs','variant','probe','status','mean_us','p99_us','signed_replays','isolation_pass','first_errors') if case.get(k) is not None} for case in evidence['cases']]
  result['exit_code']=q.returncode;return result
 except Exception as exc:return dict(host=host,status='OUTPUT_UNAVAILABLE',error_type=type(exc).__name__)
if __name__=='__main__':
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(run,['90.90.93.84','90.90.93.188']))
 result=dict(hosts=rows,comparison='Per-host MEM vs Ready16 SDK w32; Graph correctness separate from eager profiler')
 Path('ready16-two-host-result.json').write_text(json.dumps(result,indent=2))
 text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096;print(text)
 assert all(row.get('status')=='PASS' for row in rows),'Inspect incomplete host receipts; do not replay completed tests'
