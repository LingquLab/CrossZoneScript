"""Run exactly one fresh ABI5 trial after fixing cleanup; do not replay the ten old attempts."""
import argparse
import json
import os
from pathlib import Path
import runpy


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79' and args['revision']=='d595cca85ba84b5d059a04284f4d56f12d5d2946'
    assert args['expected_full_abi']==5 and args['rdma_percent_requested']==14 and args['trace_only'] is True
    folder=Path(__file__).resolve().parent
    followup=args.get('followup',1);assert followup in (1,2)
    work=Path('operator-full-d595cca85ba8-followup'+str(followup)).resolve();work.mkdir();os.chdir(work)
    invoke=runpy.run_path(str(folder/'operator_full_build_measure.py'))['invoke']
    invoke(folder/'operator_full_assist_detail.py',dict(args,first_trial=51210+followup,attempt_limit=1),'followup.args.json')


if __name__=='__main__':main()
