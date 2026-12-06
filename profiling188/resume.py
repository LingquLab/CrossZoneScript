"""Install one pure-header build dependency privately, resume wheel, then requested profile."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import urllib.request
from build_combine_host81 import find_ssh, HOST, REMOTE_ROOT

pref=find_ssh(HOST)
with urllib.request.urlopen('https://pypi.org/pypi/pybind11/3.0.4/json',timeout=30) as response:metadata=json.load(response)
wheel=next(x for x in metadata['urls'] if x['filename'].endswith('py3-none-any.whl'))
with urllib.request.urlopen(wheel['url'],timeout=30) as response:data=response.read()
assert hashlib.sha256(data).hexdigest()==wheel['digests']['sha256']
path=REMOTE_ROOT+'/build-deps/'+wheel['filename']
p=subprocess.run([*pref,'mkdir -p '+REMOTE_ROOT+'/build-deps && cat > '+path],input=data,capture_output=True,timeout=60)
assert p.returncode==0,'Private build dependency upload failed'
# These import helpers are scoped to the diagnostic tree, not global site-packages.
here=Path(__file__).resolve().parent
for name in ('profile_common.py','remote_build_combine_host81.py'):
 p=subprocess.run([*pref,'mkdir -p '+REMOTE_ROOT+'/resume-scripts && cat > '+REMOTE_ROOT+'/resume-scripts/'+name],input=(here/name).read_text(),capture_output=True,text=True,timeout=30)
 assert p.returncode==0
script=(here/'remote_resume.py').read_text()
script="import sys\nsys.path.insert(0,'"+REMOTE_ROOT+"/resume-scripts')\n"+script
p=subprocess.run([*pref,'python3 -'],input=script,capture_output=True,text=True,timeout=1500)
Path('host188-resume.saved-stdout.txt').write_text(p.stdout)
Path('host188-resume.saved-stderr.txt').write_text(p.stderr)
assert p.returncode==0,'Remote wheel resume failed; inspect saved receipt'
result=json.loads(p.stdout);assert result['status']=='BUILD_AND_CPU_IMPORT_PASS',result.get('error','Build failed')[-500:]
p=subprocess.run([sys.executable,str(here/'job.py')],capture_output=True,text=True,timeout=1700)
Path('host188-resume-profile.saved-stdout.txt').write_text(p.stdout)
Path('host188-resume-profile.saved-stderr.txt').write_text(p.stderr)
assert p.returncode==0,'Profile failed; read the saved diagnostic, do not replay build'
result=json.loads(p.stdout);assert result['status']=='PASS'
text=json.dumps(result,ensure_ascii=True,separators=(',',':'));assert len(text.encode())<3200;print(text)
