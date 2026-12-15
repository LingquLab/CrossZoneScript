"""Build and test the full operator's paired CQ reclaim, with the established BS512 setup."""
import argparse
import json
import os
from pathlib import Path
import runpy


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    revision='02360dd9521cbd29b7af03f3d61e5c8fb3f33dd5'
    assert args['host']=='root@90.90.93.79' and args['revision']==revision
    assert args['operator_revision']=='d595cca85ba84b5d059a04284f4d56f12d5d2946'
    assert args['expected_operator_changes']==['kernel/operator_head.cpp']
    assert args['expected_full_abi']==5 and args['rdma_percent_requested']==14 and args['trace_only'] is True
    folder=Path(__file__).resolve().parent
    work=Path('operator-full-'+revision[:12]+'-cq-pair').resolve();work.mkdir();os.chdir(work)
    invoke=runpy.run_path(str(folder/'operator_full_build_measure.py'))['invoke']
    invoke(folder/'operator_full_assist_detail.py',dict(args,first_trial=51201,attempt_limit=10),'pair-cq.args.json')


if __name__=='__main__':main()
