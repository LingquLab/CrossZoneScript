"""Run a bounded sequence of saved dependent phases and stop on the first failure."""
import argparse
import json
import logging
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from control import main

if __name__=='__main__':
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    options=json.loads(parser.parse_args().args_file.read_text())
    steps=options['steps'];assert 1<=len(steps)<=4
    results=[]
    for step in steps:
        assert step['action'] in ('prepare','deploy','block','collect','diagnose')
        value=main(step)
        results.append(dict(step=step,result=value))
        if value.get('status')=='WAITING_FOR_IDLE':break
    print(json.dumps(dict(steps=results)))
