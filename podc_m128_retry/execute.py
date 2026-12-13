"""Finish offline verification before starting the prepared, bounded 64P retest."""
import contextlib,io,json
import prepare,run

def main():
 with contextlib.redirect_stdout(io.StringIO()) as capture:code=prepare.main()
 preparation=json.loads(capture.getvalue())
 if code:
  print(json.dumps(dict(stage='offline_verification_failed',pass_=False,preparation=preparation)))
  return code
 with contextlib.redirect_stdout(io.StringIO()) as capture:code=run.main()
 benchmark=json.loads(capture.getvalue())
 print(json.dumps(dict(stage=benchmark['stage'],pass_=not code,preparation=preparation,benchmark=benchmark)))
 return code

if __name__=='__main__':raise SystemExit(main())
