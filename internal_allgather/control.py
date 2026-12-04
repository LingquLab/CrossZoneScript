"""Commit-pinned operational entry for kernel-internal route AllGather."""
import argparse
import json
import logging
from pathlib import Path
import shlex
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'route_allgather'))
from prepare import HOSTS, connect, execute

if __name__ == '__main__':
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    options = json.loads(parser.parse_args().args_file.read_text())
    manifest = json.loads((HERE/'candidate.json').read_text())
    state = Path('evidence/internal-allgather')/manifest['candidate_commit']
    state.mkdir(parents=True, exist_ok=True)
    action = options['action']
    assert action in ('build', 'diagnose', 'compile_only', 'compile_headers')
    if action == 'build':
        assert not (state/'build.started.json').exists(), 'Inspect saved build before any replay'
        (state/'build.started.json').write_text(json.dumps(manifest))
    if action == 'compile_only':
        assert not (state/'compile.started.json').exists(), 'Inspect compiler effects before replay'
        (state/'compile.started.json').write_text(json.dumps(manifest))
    if action == 'compile_headers':
        assert not (state/'compile_headers.started.json').exists(), 'Inspect compiler effects before replay'
        assert not json.loads((state/'compile_only.json').read_text()).get('ok')
        (state/'compile_headers.started.json').write_text(json.dumps(manifest))
    remote_action = 'compile_only' if action == 'compile_headers' else action
    source = (HERE/'remote_build.py').read_text()
    compile(source, 'internal_route_build.py', 'exec')
    command = ('docker exec '+('-i ' if action == 'build' else '')
               +'deepep_test /usr/local/python3.12.13/bin/python -c '+shlex.quote(source)
               +' '+remote_action+' '+shlex.quote(json.dumps(manifest)))
    client = connect(HOSTS[0])
    try:
        result = dict(host=HOSTS[0], **execute(client, command,
            (HERE/manifest['archive']).read_bytes() if action == 'build' else None,
            timeout=2100 if action == 'build' else (1100 if action in ('compile_only', 'compile_headers') else 60)))
    finally:
        client.close()
    if action == 'diagnose':
        result['saved_build'] = json.loads((state/'build.json').read_text())
        if (state/'compile_only.json').exists():
            result['saved_compile'] = json.loads((state/'compile_only.json').read_text())
    if action == 'diagnose' and (state/'compile_headers.json').exists():
        result['saved_header_compile'] = json.loads((state/'compile_headers.json').read_text())
    (state/(action+'.json')).write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    assert result.get('ok'), 'Read saved build evidence; do not replay'
