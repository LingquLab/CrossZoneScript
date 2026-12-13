"""Offline verification, then one bounded foreground chunk of conflict-only retries."""
import contextlib,io,json
import prepare


def main():
 with contextlib.redirect_stdout(io.StringIO()) as capture:code=prepare.main()
 preparation=json.loads(capture.getvalue())
 if code:
  print(json.dumps(dict(stage='offline_verification_failed',pass_=False,preparation=preparation)));return code
 source='import subprocess,sys\np=subprocess.run(["python3",'+repr(prepare.ROOT+'/retry_bastion.py')+'],capture_output=True,text=True,timeout=2600)\nsys.stdout.write(p.stdout);sys.stderr.write(p.stderr);raise SystemExit(p.returncode)'
 state=prepare.jump(source,2640);(prepare.WORK/'retry-state.json').write_text(json.dumps(state,indent=2),encoding='utf-8')
 print(json.dumps(state));return 0 if state.get('pass_') else 1

if __name__=='__main__':raise SystemExit(main())
