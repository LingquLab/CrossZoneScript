"""Unmodified Ready16 Reduce8 MEM with matched MEM controls and separate Graph acceptance."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
runner=(HERE/'screen_ready16_two_hosts_remote.py').read_text()
for old,new in [
 ("root=build/'recovery-host-ab-v1'", "root=build/'reduce8-ready16-mem-ab-v1'"),
 ("combine='baseline' if mode=='mem' else '4x4'", "combine='baseline' if mode=='mem' else 'reduce8'"),
 ("'--wave-fm','urma'", "'--wave-fm','mem'"),
 ("planned=6,cases=[],active=None", "planned=6,cases=[],active=None,topology='reduce8',fm='mem',clos='urma',ready_replicas=16,sdk_batch=32"),
]:
 assert runner.count(old)==1,old
 runner=runner.replace(old,new)
code="HOST='90.90.93.84'\nBUILD_ROOT='/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1'\nBASELINE_ROOT='/root/deepep-build-validation/ep16-native-clos-c10a407-host84-build-v1'\n"
code+='MANIFEST='+repr(json.loads((HERE/'ready16-wave-granularity-profile-manifest.json').read_text()))+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+(HERE/'gate0_process_observer.py').read_text()+'\n'+runner
compile(code,'host84_reduce8_ready16','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=6500)
 Path('host84-reduce8-ready16.stdout.log').write_text(q.stdout);Path('host84-reduce8-ready16.stderr.log').write_text(q.stderr)
 result=json.loads(q.stdout);text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096;print(text)
 assert q.returncode==0 and result['status']=='PASS','Inspect saved Reduce8 evidence without replay'
