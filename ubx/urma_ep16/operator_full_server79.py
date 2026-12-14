"""Run the shared complete verifier, optionally after an authorized reboot, and retain one trace."""
import argparse
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import runpy

REVISION = '48783d03849b7abce18aab8bc4683e7eeeb69ae0'
OPERATOR = '8d800f8f9bae706a4e76b54e034d8dd55671e2c1'


def finalize(directory, host, revision, trial, remote):
    assert host in ('root@90.90.93.79','root@90.90.93.184','root@90.90.93.188')
    source = directory/'operator-full-bs512.trace.json'
    target = directory/'operator-full-bs512.trace'
    assert source.is_file() and not target.exists(), 'trace missing or final file exists; inspect saved state'
    raw = sorted(directory.glob('rank*.jsonl.trace.jsonl'))
    assert raw, 'no downloaded marks'
    query = '''import hashlib,json,pathlib,socket
assert socket.gethostname()=='__HOSTNAME__'
p=pathlib.Path('/root/ubx-ep16-urma-__REV__/operator-full-__TRIAL__/groups4-bs512')
print(json.dumps({f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in p.glob('rank*.jsonl.trace.jsonl')}))
'''.replace('__REV__',revision[:12]).replace('__TRIAL__',trial).replace('__HOSTNAME__','root-'+host.rsplit('.',1)[1])
    checked = remote(host,['python3','-I','-'],query.encode(),timeout=60)
    assert checked.returncode == 0, 'source hash query failed; files preserved'
    hashes = json.loads(checked.stdout)
    assert {p.name for p in raw} == set(hashes), 'download coverage differs from server'
    for path in raw:
        assert hashlib.sha256(path.read_bytes()).hexdigest() == hashes[path.name], 'download hash mismatch'
    data = source.read_bytes()
    events = json.loads(data)['traceEvents']
    assert events, 'empty timeline'
    combined = []
    for rank in range(16):
        part = directory/f'rank{rank}.trace.json'
        if part.is_file():
            rows = json.loads(part.read_text(encoding='utf-8'))['traceEvents']
            assert all(row['pid'] == rank for row in rows)
            combined.extend(rows)
    assert combined == events, 'merged timeline differs from individual traces'
    known = {'operator-full-bs512.trace.json','README.txt'}
    known |= {f'rank{i}.trace.json' for i in range(16)}
    known |= {f'rank{i}.jsonl.trace.jsonl' for i in range(16)}
    present = {p.name for p in directory.iterdir()}
    assert present <= known, 'unexpected files; cleanup stopped'
    digest = hashlib.sha256(data).hexdigest()
    source.rename(target)
    assert hashlib.sha256(target.read_bytes()).hexdigest() == digest
    for name in present-{'operator-full-bs512.trace.json'}:
        (directory/name).unlink()
    assert {p.name for p in directory.iterdir()} == {target.name}
    return dict(file=str(target.resolve()),bytes=target.stat().st_size,sha256=digest,
                event_count=len(events),ranks=len({e['pid'] for e in events}),
                download_hashes_verified=len(raw),only_trace_remains=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file',required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host'] == 'root@90.90.93.79'
    assert args['revision'] == REVISION and args['operator_revision'] == OPERATOR
    assert args['trial'] in ('trial2','trial3','trial4','trial5','trial6','trial7','trial8','trial9')
    reboot = args.get('reboot_before_test',False)
    assert isinstance(reboot,bool) and reboot == (args['trial'] in ('trial3','trial9'))
    if reboot:
        assert args['request_id']==('server79-full-bs512-reboot-2' if args['trial']=='trial9' else 'server79-full-bs512-reboot-1')
    directory = Path(args['directory'])
    assert not directory.exists(), 'destination exists; do not rerun'
    folder = Path(__file__).resolve().parent
    capture = io.StringIO()
    status = dict(host=args['host'],revision=REVISION,operator_revision=OPERATOR,
                  reboot=reboot,rerun=False,phase='reboot' if reboot else 'build-test-collect')
    receipt = Path('server79-full-'+REVISION[:12]+'-'+args['trial']+'.green.json')
    assert not receipt.exists(), 'execution receipt exists; do not replay'
    receipt.write_text(json.dumps(status),encoding='utf-8')
    exit_code = 0
    try:
        with redirect_stdout(capture):
            if reboot:
                runpy.run_path(str(folder/'operator_full_reboot79.py'),run_name='__main__')
            runpy.run_path(str(folder/'operator_full_build_measure.py'),run_name='__main__')
    except SystemExit as result:
        exit_code = result.code or 0
    except Exception as error:
        status['error_type'] = type(error).__name__
        exit_code = 10
    Path('server79-full-'+REVISION[:12]+'-'+args['trial']+'.green.log').write_text(capture.getvalue(),encoding='utf-8')
    try:
        for line in capture.getvalue().splitlines():
            row = json.loads(line)
            if 'reboot_confirmed' in row:
                status['reboot_details'] = row
            if 'built' in row:
                status['build'] = row
            if 'remote_exit' in row:
                status['run'] = {k:v for k,v in row.items() if k not in ('logs','launch_error')}
                status['ranks_with_log_errors'] = len(row.get('logs',{}))
            if 'converted' in row:
                status['trace_coverage'] = row['ranks']
            if 'validation_passed' in row:
                status.update({k:v for k,v in row.items() if k!='reboot'})
        if (directory/'operator-full-bs512.trace.json').is_file():
            status['phase'] = 'verify-trace'
            namespace = runpy.run_path(str(folder/'operator_full_run.py'))
            status['trace'] = finalize(directory,args['host'],REVISION,args['trial'],namespace['remote'])
        status['phase'] = 'complete' if exit_code == 0 and status.get('validation_passed') else 'failed'
    except Exception as error:
        status.update(phase='trace-finalize-failed',error_type=type(error).__name__)
        exit_code = 10
    status['exit_code'] = exit_code
    receipt.write_text(json.dumps(status),encoding='utf-8')
    compact = dict(status)
    if len(json.dumps(compact).encode()) > 11000 and 'run' in compact:
        compact['run'] = {k:v for k,v in status['run'].items() if k not in ('round_records','trace_records')}
    if len(json.dumps(compact).encode()) > 11000:
        compact.pop('run',None)
        compact['full_summary_saved_locally'] = True
    output = json.dumps(compact,separators=(',',':'))
    assert len(output.encode()) < 11000
    print(output)
    return exit_code


if __name__ == '__main__':
    raise SystemExit(main())
