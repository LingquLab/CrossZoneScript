"""Build the frozen EP16 baseline on host184, then run only its requested BS512 case."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    path=parser.parse_args().args_file.resolve();args=json.loads(path.read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.184' and args['bs']==512
    assert args['revision']=='ccfe74629aad0a1dc612fec11df6ac2bca5269b6'
    stage=Path(__file__).parent.parent/'urma_ep16/stage.py'
    result=subprocess.run([sys.executable,str(stage),'--args-file',str(path)],capture_output=True,timeout=1900)
    log=Path('ep16-baseline-bs512-184-build.green.log');log.write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'baseline build failed; evidence retained in '+str(log)
    result=subprocess.run([sys.executable,str(Path(__file__).with_name('baseline512.py')),'--args-file',str(path)],
                          capture_output=True,timeout=720)
    Path('ep16-baseline-bs512-184-run.green.log').write_bytes(result.stdout+result.stderr)
    if result.returncode:
        raise RuntimeError('BS512 baseline failed; '+result.stderr.decode(errors='replace')[-2200:])
    row=json.loads(result.stdout);assert row['test_passed'] and row['revision']==args['revision']
    print(json.dumps(row,separators=(',',':')))


if __name__=='__main__':main()
