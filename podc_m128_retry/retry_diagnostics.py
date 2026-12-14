"""Read saved evidence for the explicit retry; never launch NPU work."""
import contextlib
import io
import json
from pathlib import Path

import environment_smoke_diagnostics as diagnostics
from retry_environment_smoke import ATTEMPT


def main():
    original = diagnostics.remote_source
    def source():
        extra = "\np=root/" + repr(ATTEMPT + '-receipt.json') + "\nout['explicit_retry_receipt']=json.loads(p.read_text()) if p.is_file() else None\n"
        return original().replace('print(json.dumps(out))', extra + 'print(json.dumps(out))')
    diagnostics.remote_source = source
    with contextlib.redirect_stdout(io.StringIO()) as capture:
        diagnostics.main()
    result = json.loads(capture.getvalue())
    result['stage'] = 'm128_explicit_retry_saved_diagnostics'
    execution = Path(__file__).resolve().parents[5] / 'podc-m128-bs256-explicit-retry-20261214-1' / '1' / 'execution'
    result['bridge_capture_files'] = []
    if execution.is_dir():
        for path in sorted(execution.iterdir()):
            if not path.is_file():
                continue
            entry = dict(name=path.name, bytes=path.stat().st_size)
            if 'stderr' in path.name.lower():
                with path.open('rb') as handle:
                    handle.seek(max(0, path.stat().st_size - 2400))
                    entry['tail'] = handle.read().decode('utf-8', errors='replace')
            result['bridge_capture_files'].append(entry)
    payload = json.dumps(result)
    assert len(payload.encode()) < 60000
    print(payload)


if __name__ == '__main__':
    main()
