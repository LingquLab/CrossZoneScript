"""Build then profile on host188. Stop on failure and read existing diagnostics once."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import build_combine_host81 as build
import run as profile_run

capture=io.StringIO()
phase='prior-build-state'
result={}
try:
    pref=build.find_ssh(build.HOST)
    p=subprocess.run([*pref,'test -d '+build.REMOTE_ROOT],capture_output=True,timeout=20)
    assert p.returncode in (0,1),'Cannot inspect build directory'
    if p.returncode==0:
        p=subprocess.run([*pref,'cat '+build.REMOTE_ROOT+'/build-result.json'],capture_output=True,text=True,timeout=20)
        assert p.returncode==0,'Existing incomplete build; do not replay'
        result=json.loads(p.stdout)
    else:
        phase='build'
        with contextlib.redirect_stdout(capture):build.main()
        Path('host188-job-build.saved.txt').write_text(capture.getvalue())
        result=json.loads(capture.getvalue().strip().splitlines()[-1])
    assert result['status']=='BUILD_AND_CPU_IMPORT_PASS',result.get('error','Build not successful')[-500:]
    phase='profile-mask14'
    config=Path('host188-job-profile-args.json');config.write_text(json.dumps({'mask':14}))
    sys.argv=[str(Path(__file__)), '--args-file',str(config.resolve())]
    capture=io.StringIO()
    with contextlib.redirect_stdout(capture):profile_run.main()
    Path('host188-job-profile.saved.txt').write_text(capture.getvalue())
    report=json.loads(capture.getvalue().strip().splitlines()[-1])
    report['cann']='/usr/local/Ascend/cann-9.2.T101'
    report['wheel_sha256']=result.get('wheel_sha256')
    assert report['status']=='PASS'
except Exception as exc:
    Path('host188-job-failure.saved.txt').write_text(capture.getvalue())
    report={'status':'FAIL','phase':phase,'error':type(exc).__name__+': '+str(exc)[-500:]}
    try:
        d=subprocess.run([sys.executable,str(Path(__file__).with_name('diagnose.py'))],capture_output=True,text=True,timeout=125)
        Path('host188-job-diagnostic.saved.txt').write_text(d.stdout+d.stderr)
        if d.returncode==0:report['diagnostic']=json.loads(d.stdout)
    except Exception as diagnostic_error:report['diagnostic_error']=type(diagnostic_error).__name__
text=json.dumps(report,ensure_ascii=True,separators=(',',':'))
assert len(text.encode())<3200,'Summary is saved locally; return a bounded diagnostic instead'
print(text)
sys.exit(0 if report['status']=='PASS' else 1)
