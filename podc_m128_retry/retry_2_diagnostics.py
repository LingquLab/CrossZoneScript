"""Read the second retry's state and bound abort evidence in one recovery call."""
import ast
import json
from pathlib import Path

import environment_smoke_diagnostics as diagnostics
import environment_smoke_failure as failure
import prepare

ATTEMPT = 'm128-bs256-explicit-retry-20261214-2'
TASK = 'podc-' + ATTEMPT


def remote_source():
    abort = failure.source().replace(
        "assert run=='20261214T042720Z-m128-bs256-environment-smoke'",
        "assert run==json.loads((root/" + repr(ATTEMPT + '-receipt.json') + ").read_text())['run_id']",
    )
    code = '''import contextlib,io,json,pathlib,collections
with contextlib.redirect_stdout(io.StringIO()) as capture:exec(BASE_VALUE,{})
out=json.loads(capture.getvalue());root=pathlib.Path(ROOT_VALUE)
p=root/RECEIPT_VALUE;receipt=json.loads(p.read_text()) if p.is_file() else None
out['explicit_retry_receipt']=receipt
current=out.get('environment-smoke-state.json',{}).get('run_id')
out['retry_run_matches_receipt']=bool(receipt and receipt.get('run_id')==current)
if out['retry_run_matches_receipt']:
 with contextlib.redirect_stdout(io.StringIO()) as capture:exec(ABORT_VALUE,{})
 evidence=json.loads(capture.getvalue())
 for node in evidence['nodes']:
  container=node.get('evidence',{}).get('container',{});rows=container.pop('rows',[])
  container['stage_counts']=dict(collections.Counter(r['stage'] for r in rows))
  container['correctness_pass_count']=sum(bool(r.get('correctness')) and all(v=='PASS' for k,v in r['correctness'].items() if k!='rounds') for r in rows)
  container['rank_errors']=[r for r in rows if r.get('error_type')][:2]
 out['abort_evidence']=evidence
print(json.dumps(out))
'''.replace('ROOT_VALUE', repr(prepare.ROOT)).replace('RECEIPT_VALUE', repr(ATTEMPT + '-receipt.json')).replace('ABORT_VALUE', repr(abort)).replace('BASE_VALUE', repr(diagnostics.remote_source()))
    ast.parse(code)
    ast.parse(abort)
    return code


def main():
    result = dict(stage='m128_second_retry_saved_diagnostics', read_only=True, test_relaunched=False,
                  saved=prepare.jump(remote_source(), 150))
    runs = next((path for path in Path(__file__).resolve().parents if path.name == 'runs'), None)
    execution = runs / TASK / '1' / 'execution' if runs else None
    result['bridge_capture_files'] = []
    if execution and execution.is_dir():
        for path in sorted(execution.iterdir()):
            if not path.is_file():
                continue
            entry = dict(name=path.name, bytes=path.stat().st_size)
            if 'stderr' in path.name.lower():
                with path.open('rb') as stream:
                    stream.seek(max(0, path.stat().st_size - 2400))
                    entry['tail'] = stream.read().decode('utf-8', errors='replace')
            result['bridge_capture_files'].append(entry)
    payload = json.dumps(result)
    assert len(payload.encode()) < 60000
    prepare.WORK.mkdir(parents=True, exist_ok=True)
    (prepare.WORK / (ATTEMPT + '-diagnostics.json')).write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(payload)


if __name__ == '__main__':
    main()
