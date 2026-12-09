"""One bounded original-candidate retry after saved SIGTERM, preserving original receipt."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
runner=(HERE/'screen_ready16_two_hosts_remote.py').read_text().replace("root=build/'recovery-host-ab-v1'","root=build/'recovery-host-ab-v2'")
# Verify no prior active operation before creating a distinct recovery receipt.
needle="cfg=json.loads((build/'config.json').read_text());plain_runtime=p['runtimes']['wave']"
check="\nprior=json.loads((build/'recovery-host-ab-v1/receipt.json').read_text());assert prior['status']=='FAIL' and prior['completed']==0 and prior.get('active') is None\n"
assert runner.count(needle)==1;runner=runner.replace(needle,needle+check)
code="HOST='90.90.93.84'\nBUILD_ROOT='/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1'\nBASELINE_ROOT='/root/deepep-build-validation/ep16-native-clos-c10a407-host84-build-v1'\n"
code+='MANIFEST='+repr(json.loads((HERE/'ready16-wave-granularity-profile-manifest.json').read_text()))+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+(HERE/'gate0_process_observer.py').read_text()+'\n'+runner
compile(code,'host84_original_retry','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=6500)
 Path('host84-original-retry.stdout.log').write_text(q.stdout);Path('host84-original-retry.stderr.log').write_text(q.stderr)
 result=json.loads(q.stdout);text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096;print(text)
 assert q.returncode==0 and result['status']=='PASS','Inspect recovery evidence; do not loop SIGTERM retries'
