"""Run one full-profile case and compare its recorded split decisions with the fixture oracle."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE=Path(__file__).resolve().parent


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument('--args-file',type=Path,required=True)
    path=cli.parse_args().args_file
    args=json.loads(path.read_text(encoding='utf-8'))
    assert len(args['sizes'])==1 and args['profile_mode']=='full'
    run=subprocess.run([sys.executable,str(HERE/'run_and_save.py'),'--args-file',str(path)],
                       capture_output=True,timeout=1900)
    Path('split-diagnostic-run.log').write_bytes(run.stdout+run.stderr)
    if run.returncode:
        print(json.dumps(dict(run_exit=run.returncode)))
        return 1
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temporary:
        request=Path(temporary)/'check.json'
        request.write_text(json.dumps(dict(cases=[[args['revision'],args['sizes'][0],args['percent'],args['attempt']]])),
                           encoding='utf-8')
        check=subprocess.run([sys.executable,str(HERE/'check_split.py'),'--args-file',str(request)],
                             capture_output=True,timeout=120)
    Path('split-diagnostic-check.log').write_bytes(check.stdout+check.stderr)
    assert check.returncode==0
    print(json.dumps(dict(run_passed=True,split=json.loads(check.stdout)),separators=(',',':')))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
