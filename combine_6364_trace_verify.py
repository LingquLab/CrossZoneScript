"""Build the typed-write fix, validate EP8 records, then collect EP16 stages."""
from pathlib import Path
import argparse
import json
import sys
import combine_6364_trace_prepare as prepare
import combine_63_trace_probe as single
import combine_6364_trace_run as distributed

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    if not args.get('prepared') and prepare.main():
        return 1
    if single.main(args['revision']):
        return 1
    return distributed.main()

if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__}),file=sys.stderr)
        sys.exit(1)
