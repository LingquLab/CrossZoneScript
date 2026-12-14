"""Retry the verified harness fix in a new directory, preserving the failed run."""
import build
import execute

PREVIOUS_ROOT = build.ROOT
build.ROOT = PREVIOUS_ROOT + '-v2'
original_source = execute.source


def source():
    proof = '''import json,pathlib
previous=pathlib.Path(PREVIOUS_ROOT)/'prestart-state.json';prior=json.loads(previous.read_text())
assert prior['run_id']=='20261214T055304Z-m128-bs256-prestarted' and prior['stage']=='prestart_case_failed_or_incomplete' and not prior['pass_']
assert len(prior['cleanup'])==8 and all(not row['active_task_processes'] for row in prior['cleanup'])
'''.replace('PREVIOUS_ROOT', repr(PREVIOUS_ROOT))
    return proof + original_source()


if __name__ == '__main__':
    execute.source = source
    execute.WORK = execute.WORK / 'retry-v2'
    raise SystemExit(execute.main())
