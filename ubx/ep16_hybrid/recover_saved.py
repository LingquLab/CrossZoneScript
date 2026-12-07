"""Read and save traces already produced by a previous EP16 benchmark."""
import argparse
import json
from pathlib import Path
import re

from run import HERE, ssh
from run_and_save import DEST, save_trace


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision, percent, attempt = args['revision'], args['percent'], args['attempt']
    assert re.fullmatch('[a-f0-9]{40}', revision)
    assert isinstance(percent, int) and 0 <= percent <= 50
    assert isinstance(attempt, int) and 1 <= attempt <= 99
    sizes = args['sizes']
    assert sizes and len(sizes) == len(set(sizes)) and set(sizes) <= {32, 64, 128, 256, 512}
    destination = DEST / revision[:7]
    destination.mkdir(parents=True, exist_ok=True)
    log = Path.cwd() / f'ep16-rdma{percent}-{attempt}-recovery.log'
    report = dict(revision=revision, percent=percent, trace_dir=str(destination), results=[])
    source = (HERE/'run_remote.py').read_text(encoding='utf-8')
    read_summary = 'summary = json.loads'
    summary_code = read_summary + source.split(read_summary, 1)[1]
    for size in sizes:
        code = f"""import hashlib, json, sys
from pathlib import Path
from collections import defaultdict
root=Path(sys.argv[1])
revision, batch, percent, attempt=sys.argv[2:]
case=root/f'bs{{batch}}-full-rdma{{percent}}-{{attempt}}'
cleanup_path=root/(case.name+'-cleanup.json')
cleanup=json.loads(cleanup_path.read_text()) if cleanup_path.is_file() else {{}}
if not all((case/name).is_file() for name in ('summary.json','dispatch.last.trace.json')):
    print(json.dumps(dict(bs=int(batch),passed=False,phase='no saved trace',cleanup=cleanup)))
    raise SystemExit(0)
""" + summary_code
        remote = ssh(['python3','-','/root/ubx-ep16-hybrid-'+revision[:12],revision,str(size),str(percent),
                      str(attempt)], log, data=code.encode(), timeout=45)
        if remote.returncode:
            report['results'].append(dict(bs=size,passed=False,ssh_exit=remote.returncode))
            continue
        row = json.loads(remote.stdout)
        if row.get('passed') is not False:
            assert row.pop('revision')==revision and row['percent']==percent and row['bs']==size
            save_trace(row, destination, log)
            row['passed']=True
        report['results'].append(row)
    receipt = destination/f'rdma{percent}-recovered-attempt-{attempt}.json'
    receipt.write_text(json.dumps(report,separators=(',',':')),encoding='utf-8')
    print(json.dumps(report,separators=(',',':')))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
