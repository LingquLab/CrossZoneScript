"""Check exact operator source differences once before cleanup and trial retries."""
import argparse
import json
from pathlib import Path
import re
import runpy


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host'] in ('root@90.90.93.79', 'root@90.90.93.184', 'root@90.90.93.188')
    revisions = (args['revision'], args['operator_revision'])
    assert all(re.fullmatch('[0-9a-f]{40}', value) for value in revisions)
    root, baseline = ('/root/ubx-ep16-urma-' + value[:12] for value in revisions)
    expected = args.get('expected_operator_changes', [])
    assert isinstance(expected, list)
    module = runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))
    result = module['remote'](args['host'],
        ['python3', '-', root, baseline, json.dumps(expected)],
        module['SOURCE_QUERY'].encode(), timeout=120)
    Path('operator-source-preflight-' + revisions[0][:12] + '.green.log').write_bytes(result.stdout + result.stderr)
    assert result.returncode == 0, 'operator source preflight failed; no trial launched; see retained source-check log'
    print(json.dumps({'source_preflight': True, 'revision': revisions[0],
                      'baseline': revisions[1], 'expected_changes': expected}))


if __name__ == '__main__':
    main()
