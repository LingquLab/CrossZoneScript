"""Verify offline, recover completed BS256, then run only the missing BS1024 case."""
import contextlib,io,json
import prepare

def main():
 with contextlib.redirect_stdout(io.StringIO()) as capture:code=prepare.main()
 preparation=json.loads(capture.getvalue())
 if code:
  print(json.dumps(dict(stage='offline_verification_failed',pass_=False,preparation=preparation)));return code
 source='import subprocess,sys\np=subprocess.run(["python3",'+repr(prepare.ROOT+'/recover_bastion.py')+'],capture_output=True,text=True,timeout=150)\nsys.stdout.write(p.stdout);sys.stderr.write(p.stderr);raise SystemExit(p.returncode)'
 recovery=prepare.jump(source,180)
 (prepare.WORK/'recovery-state.json').write_text(json.dumps(recovery,indent=2),encoding='utf-8')
 if not recovery['pass_']:
  print(json.dumps(dict(stage='recovery_failed',pass_=False,recovery=recovery)));return 1
 source='import json,pathlib,sys\nroot=pathlib.Path('+repr(prepare.ROOT)+');sys.path.insert(0,str(root))\nimport controller\ncase=json.loads((root/"bs256-recovered.json").read_text());assert case["recovered_from_saved_records"]\nraise SystemExit(controller.main(resume=[case]))'
 benchmark=prepare.jump(source,2130)
 (prepare.WORK/'benchmark-state.json').write_text(json.dumps(benchmark,indent=2),encoding='utf-8')
 print(json.dumps(dict(stage=benchmark['stage'],pass_=benchmark['pass_'],recovery=recovery,benchmark=benchmark)))
 return 0 if benchmark['pass_'] else 1

if __name__=='__main__':raise SystemExit(main())
