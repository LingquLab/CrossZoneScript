"""Verify saved per-token mixed-hop traffic and compare with the group-based run.

Read green-local traces only. Source first-hop residuals may submit fewer than
32 records; those submissions are distinct from the normal full relay batches.
"""
import argparse,json,re
from pathlib import Path
from clos_first_trace84 import BASE,EXPECTED_NEW,analyze

GROUP=('6587000',2,'095afd79414b21a7adc0cc2997d613f9b90b3749a9646ac04f0f06dd28703732')
EXPECTED_TOKEN=((9633,5788),(9564,5823),(9592,5930),(9609,5852))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision=args['revision'];digest=args['trace_sha256'];attempt=int(args.get('attempt',2))
    assert re.fullmatch('[a-f0-9]{40}',revision) and re.fullmatch('[a-f0-9]{64}',digest)
    previous_rows,previous=analyze(*GROUP,EXPECTED_NEW,detail=True)
    current_rows,current=analyze(revision,attempt,digest,EXPECTED_TOKEN,allow_source_drain=True,detail=True)
    saved=BASE/'server84'/revision[:7]/'token-mixed-verification.json'
    saved.write_text(json.dumps(dict(previous=previous_rows,current=current_rows),separators=(',',':')),encoding='utf-8')
    result=dict(trace_verified=True,group_exit_requests_verified=True,source_max128_verified=True,
        later_batch_limit32_verified=True,urma_before_mem_verified=True,
        time_reference='each core Dispatch start; last saved round; doorbells are issue, not transfer completion',
        note='partial later histogram includes source first-hop drains and final URMA tails; trace alone does not distinguish them',
        previous_group=previous,current_token=current)
    text=json.dumps(result,separators=(',',':'));assert len(text.encode())<5700
    print(text)


if __name__=='__main__':
    main()
