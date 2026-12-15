"""One previously passed ABI4/RDMA14 trial under the current clock and cleanup setup."""
import argparse
import json
import os
from pathlib import Path
import runpy


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    baseline='5ec5eaaee3c6375841643bacf5f4ed6568da872a'
    assert args['host']=='root@90.90.93.79' and args['revision']==args['operator_revision']==baseline
    assert args['expected_operator_changes']==[] and args['expected_full_abi']==4 and args['rdma_percent_requested']==14
    assert args['trace_only'] is True
    folder=Path(__file__).resolve().parent
    work=Path('operator-full-d595cca85ba8-abi4-control1').resolve();work.mkdir();os.chdir(work)
    invoke=runpy.run_path(str(folder/'operator_full_build_measure.py'))['invoke']
    invoke(folder/'operator_full_assist_detail.py',dict(args,first_trial=51213,attempt_limit=1),'control.args.json')


if __name__=='__main__':main()
