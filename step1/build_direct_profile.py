"""Select one healthy host, archive exact source, isolated wheel then bounded smoke."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from transport import find_ssh

SHA='c57c0bbde4a9ee8373bb67c8a69566f7fd281c21'
BRANCH='codex/ubx-ep16-combine-direct-profile'
HERE=Path(__file__).resolve().parent
health_source=(HERE/'health.py').read_text()
probe=health_source+"\nprint(json.dumps(check_cards_idle(),separators=(',',':')))\n"
choices=[
 dict(host='90.90.93.81',label='host81',cann='/usr/local/Ascend/cann-9.3.0',sdk='/root/deepep-build-validation/polish-host81-frozenA-env-v1/sdk',python='/home/miniforge3/envs/tyf_py311/bin/python',third_party='/root/deepep-build-validation/baseline807-host81-6473-v1/source/third-party'),
 dict(host='90.90.93.188',label='host188',cann='/usr/local/Ascend/cann-9.2.T101',sdk='/root/deepep-build-validation/frozen-A-sdk-host188-v1/shmem',python='/root/deepep-build-validation/ubx-ep16-combine-profile-a844da6-host188-v1/build-env/bin/python',third_party='/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host188-cann93-v1/source/third-party')]
report={'revision':SHA,'admission':[]};stage='host-admission'
try:
    selected=None
    for cfg in choices:
        try:
            pref=find_ssh(cfg['host'])
            p=subprocess.run([*pref,'python3 -'],input=probe,capture_output=True,text=True,timeout=50)
            assert p.returncode==0
            d=json.loads(p.stdout);report['admission'].append({'host':cfg['host'],**d})
            if d['idle16']:selected=cfg;break
        except Exception as exc:report['admission'].append({'host':cfg['host'],'error':type(exc).__name__})
    assert selected,'No healthy idle16 host; do not start build/test'
    cfg=selected;cfg['revision']=SHA
    cfg['root']='/root/deepep-build-validation/ubx-ep16-combine-direct-profile-'+SHA[:7]+'-'+cfg['label']+'-v1'
    report.update(host=cfg['host'],root=cfg['root'],cann=cfg['cann'])
    Path('direct-selected-host.json').write_text(json.dumps(cfg,indent=2))
    stage='source'
    with tempfile.TemporaryDirectory(prefix='direct-source-') as temp:
        repo=Path(temp)/'repo'
        p=subprocess.run(['git','clone','--depth','1','--branch',BRANCH,'https://github.com/qizhiliu0639/DeepEP.git',str(repo)],capture_output=True,timeout=120)
        assert p.returncode==0,'Pinned source clone failed: '+p.stderr.decode(errors='replace')[-350:]
        actual=subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD'],text=True).strip();assert actual==SHA
        data=subprocess.check_output(['git','-C',str(repo),'archive','--format=tar',SHA])
    p=subprocess.run([*pref,'mkdir '+cfg['root']+' && mkdir '+cfg['root']+'/source && tar -xf - -C '+cfg['root']+'/source'],input=data,capture_output=True,timeout=90)
    assert p.returncode==0,'Fresh source upload failed; do not overwrite existing root'
    p=subprocess.run([*pref,'cat > '+cfg['root']+'/config.json'],input=json.dumps(cfg),capture_output=True,text=True,timeout=30);assert p.returncode==0
    for name in ['remote_build.py','remote_device.py','health.py','npu_smoke.py','reference.py']:
        p=subprocess.run([*pref,'mkdir -p '+cfg['root']+'/scripts && cat > '+cfg['root']+'/scripts/'+name],input=(HERE/name).read_text(),capture_output=True,text=True,timeout=30);assert p.returncode==0
    stage='native-build'
    p=subprocess.run([*pref,'python3 '+cfg['root']+'/scripts/remote_build.py '+cfg['root']+'/config.json'],capture_output=True,text=True,timeout=1500)
    Path('direct-build.saved-stdout.txt').write_text(p.stdout);Path('direct-build.saved-stderr.txt').write_text(p.stderr)
    assert p.returncode==0,'Remote build command failed'
    d=json.loads(p.stdout);assert d['status']=='BUILD_AND_CPU_IMPORT_PASS',d.get('error','Build failed')[-500:]
    report['build']={k:d[k] for k in ['status','wheel_sha256','timings'] if k in d}
    stage='direct-smoke'
    p=subprocess.run([*pref,'python3 '+cfg['root']+'/scripts/remote_device.py '+cfg['root']+'/config.json smoke'],input='',capture_output=True,text=True,timeout=250)
    report['smoke_ssh']={'exit_code':p.returncode,'stdout_bytes':len(p.stdout.encode()),'stderr_bytes':len(p.stderr.encode())}
    Path('direct-smoke.saved-stdout.txt').write_text(p.stdout);Path('direct-smoke.saved-stderr.txt').write_text(p.stderr)
    if p.stdout.strip():report['smoke']=json.loads(p.stdout)
    assert p.returncode==0,'Direct smoke failed; no full validation or profiling launched'
    assert report['smoke']['status']=='PASS'
    report['status']='PASS'
except Exception as exc:report.update(status='FAIL',stage=stage,error=str(exc)[-500:])
text=json.dumps(report,ensure_ascii=True,separators=(',',':'));assert len(text.encode())<3200
Path('direct-build-smoke.result.json').write_text(text)
print(text)
sys.exit(0 if report['status']=='PASS' else 1)
