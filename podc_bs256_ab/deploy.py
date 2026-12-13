"""Stage already-built artifacts and all commands before waiting for NPU resources."""
import base64,hashlib,json
from pathlib import Path
from transport import WORK,ROOT,COMMITS,jump

def main():
 state=json.loads((WORK/'prepare-state.json').read_text(encoding='utf-8'));assert state['pass_'] and state['commits']==COMMITS
 scripts=['worker.py','native_profile.py','request_abort.py','measurement_finished.py','profile_analysis.py','launch.py','lease.py','occupancy.py','ownership_guard.py','verify_server.py','cache_tools.py','extract_prepared.py','deploy_host.py']
 here=Path(__file__).parent
 payloads={name:(here/name).read_bytes() for name in scripts+['controller.py','deploy_bastion.py']}
 cfg=dict(commits=COMMITS,builds=state['build_result']['branches'],script_hashes={name:hashlib.sha256(payloads[name]).hexdigest() for name in scripts})
 payloads['deployment-input.json']=json.dumps(cfg,indent=2).encode()
 for name,data in payloads.items():
  source='import pathlib,base64,json\np=pathlib.Path('+repr(ROOT+'/'+name)+');p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(base64.b64decode('+repr(base64.b64encode(data).decode())+'))\nprint(json.dumps(dict(pass_=True)))\n'
  jump(source,20)
 source='import subprocess,sys\np=subprocess.run(["python3",'+repr(ROOT+'/deploy_bastion.py')+'],capture_output=True,text=True,timeout=280)\nsys.stdout.write(p.stdout)\nsys.stderr.write(p.stderr)\nraise SystemExit(p.returncode)\n'
 r=jump(source,300);(WORK/'deployment-state.json').write_text(json.dumps(r,indent=2),encoding='utf-8');print(json.dumps(r));return 0 if r['pass_'] else 1

if __name__=='__main__':raise SystemExit(main())
