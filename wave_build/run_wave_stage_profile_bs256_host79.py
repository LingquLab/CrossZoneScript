"""Profile only BS256 four Wave modes with unchanged correctness and clock gates."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
PREP=r'''
import hashlib,json,shutil
from pathlib import Path
old=Path('/root/deepep-build-validation/ep16-wave-clockfix-772ff7d-host79-bs256-v1')
root=Path('/root/deepep-build-validation/ep16-wave-stageprofile-772ff7d-host79-bs256-v1')
assert not root.exists(),'Stage profiling attempt exists; inspect saved state without replay'
prior=json.loads((old/'prepare-receipt.json').read_text());assert prior['status']=='PREPARED'
root.mkdir();cfg=json.loads((old/'config.json').read_text());cfg['root']=str(root)
(root/'config.json').write_text(json.dumps(cfg,indent=2))
runtime=root/'wave-runtime';shutil.copytree(Path(prior['runtimes']['wave']['python']).parents[1],runtime,symlinks=True)
header=runtime/'lib/python3.11/site-packages/deep_ep/include/deep_ep/impls/ep/ubx_combine_ep16_wave_kernel.hpp'
namespace={};exec(INSTRUMENT,namespace);before=header.read_text();after=namespace['instrument'](before);header.write_text(after)
harness=root/'harness';shutil.copytree(Path(prior['harness']).parents[1],harness/'tests')
entry=harness/'tests/ubx/test_combine.py';text=entry.read_text()
needle='            if wave is not None:\n                actual = wave.output.detach().cpu().float().reshape(-1)'
assert text.count(needle)==1
text=text.replace(needle,'            if wave is not None:\n                from wave_profile_reader import save_profile\n                save_profile(torch, wave, args, rank)\n                actual = wave.output.detach().cpu().float().reshape(-1)')
entry.write_text(text);(entry.parent/'wave_profile_reader.py').write_text(READER);(entry.parent/'instrument_wave_profile.py').write_text(INSTRUMENT)
prior['runtimes']=dict(prior['runtimes']);prior['runtimes']['wave']=dict(prior['runtimes']['wave'],python=str(runtime/'bin/python'),diagnostic_variant='stage_cycle_profile',production_header_sha256=hashlib.sha256(before.encode()).hexdigest(),diagnostic_header_sha256=hashlib.sha256(after.encode()).hexdigest())
prior.update(root=str(root),harness=str(entry),diagnostic_only=True,device_launch=False)
(root/'prepare-receipt.json').write_text(json.dumps(prior,indent=2))
'''
code='INSTRUMENT='+repr((HERE/'instrument_wave_profile.py').read_text())+'\nREADER='+repr((HERE/'wave_profile_reader.py').read_text())+'\n'+PREP+'\nVERSIONS=["direct","4x4","reduce8","pairfold"]\nROOT='+repr('/root/deepep-build-validation/ep16-wave-stageprofile-772ff7d-host79-bs256-v1')+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+(HERE/'remote_run_five_bench.py').read_text()
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=code,capture_output=True,text=True,timeout=4200)
Path('wave-stage-profile.stdout.log').write_text(q.stdout);Path('wave-stage-profile.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Stage profiling incomplete; inspect saved receipt and active state without replay'
d=json.loads(q.stdout)
for value in d.get('correctness',{}).values():value.pop('model_errors',None)
print(json.dumps(d,separators=(',',':')))
