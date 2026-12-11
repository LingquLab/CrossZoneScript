"""Build only the name-compatible baseline runtime, then run retained baseline binaries once."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    path=parser.parse_args().args_file.resolve();args=json.loads(path.read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.188' and args['bs']==512
    assert args['revision']=='ccfe74629aad0a1dc612fec11df6ac2bca5269b6'
    request={'host':args['host'],'revision':args['compat_runtime_revision'],'runtime_only':True,
             'qualification':'','tail_diagnostics':False}
    with tempfile.TemporaryDirectory(prefix='baseline-runtime-',dir=Path.cwd()) as tmp:
        stage_args=Path(tmp).resolve()/'args.json';stage_args.write_text(json.dumps(request),encoding='utf-8')
        stage=Path(__file__).parent.parent/'urma_ep16/stage.py'
        r=subprocess.run([sys.executable,str(stage),'--args-file',str(stage_args)],capture_output=True,timeout=1900)
    log=Path('ep16-baseline-compatible-runtime-build.green.log');log.write_bytes(r.stdout+r.stderr)
    assert r.returncode==0,'compatible runtime build failed; evidence retained in '+str(log)
    r=subprocess.run([sys.executable,str(Path(__file__).with_name('baseline512.py')),'--args-file',str(path)],
                     capture_output=True,timeout=720)
    Path('ep16-baseline-compatible-runtime-run.green.log').write_bytes(r.stdout+r.stderr)
    if r.returncode:raise RuntimeError('compatible-runtime baseline failed; '+r.stderr.decode(errors='replace')[-2300:])
    row=json.loads(r.stdout);assert row['test_passed']
    print(json.dumps(row,separators=(',',':')))


if __name__=='__main__':main()
