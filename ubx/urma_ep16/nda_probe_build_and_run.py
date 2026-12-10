"""Build the pinned isolated probe, then collect its bounded length comparison."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    path=parser.parse_args().args_file
    args=json.loads(path.read_text(encoding='utf-8'));assert args.get('nda_probe') is True
    for phase,entry,timeout in [('build','stage.py',1900),('probe','nda_probe.py',900)]:
        result=subprocess.run([sys.executable,str(Path(__file__).with_name(entry)),'--args-file',str(path)],
                              capture_output=True,timeout=timeout)
        log=Path('ep16-nda-length-'+phase+'-'+args['revision'][:12]+'.green.log')
        log.write_bytes(result.stdout+result.stderr)
        if result.returncode:raise RuntimeError(phase+' failed; evidence retained in '+str(log))
        if phase=='probe':
            row=json.loads(result.stdout);assert row['collection_complete']
            print(json.dumps(row,separators=(',',':')))


if __name__=='__main__':main()
