"""Clean authorized collective holders, then run original RDMA baseline BS256 once."""
import argparse,json,os,shlex,subprocess
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);a=p.parse_args()
c=json.loads(Path(a.args_file).read_text());assert c['host']=='root@90.90.93.79'
assert c['revision']=='569856ad7c03a04bf775dd9bcd2c671d2a6a6305'
work=Path('baseline569-bs256-recheck-server79-evidence');assert not work.exists();work.mkdir()
here=Path(__file__).resolve().parent
ssh=str(Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe')
options=[ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',c['host']]
s=(here.parent/'cleanup_baseline256_79.py').read_bytes();assert len(s)<32000
r=subprocess.run([*options,'python3 - baseline569-bs256-recheck-clean79-2'],input=s,capture_output=True,timeout=180)
(work/'cleanup.stdout').write_bytes(r.stdout);(work/'cleanup.stderr').write_bytes(r.stderr)
if r.returncode:
 print(json.dumps({'test_launched':False,'phase':'cleanup','receipt':json.loads(r.stdout) if r.stdout else None,'error':r.stderr.decode(errors='replace')[-500:]}));raise SystemExit(10)
root='/root/ubx-ep16-urma-'+c['revision'][:12]
setup='set -e\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\n'
setup+='export LD_LIBRARY_PATH='+shlex.quote(root+'/runtime-install/lib:'+root+'/runtime-install/lib64:'+root+'/dispatch-build')+':"${LD_LIBRARY_PATH:-}"\n'
setup+='exec '+shlex.join(['python3','-',json.dumps(c,separators=(',',':'))])+'\n'
s=(here/'baseline569_bs256_recheck_remote79.py').read_bytes();assert len(s)<32000
r=subprocess.run([*options,shlex.join(['bash','-lc',setup])],input=s,capture_output=True,timeout=1250)
(work/'remote.stdout').write_bytes(r.stdout);(work/'remote.stderr').write_bytes(r.stderr)
try:d=json.loads(r.stdout)
except ValueError:d={'phase':'runner','test_passed':False,'error':r.stderr.decode(errors='replace')[-1200:]}
d['green_evidence']=str(work)
s=json.dumps(d);assert len(s.encode())<14000
print(s)
raise SystemExit(0 if r.returncode==0 and d.get('test_passed') else 10)
