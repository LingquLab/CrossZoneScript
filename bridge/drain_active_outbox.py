#!/usr/bin/env python3
"""Back up this session's unsent outbox while its Bridge remains running."""
import argparse
from contextlib import nullcontext
import json
from pathlib import Path

from backup_bridge_outbox import drain


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text())
    session = 'e1cbe846-5880-4402-a0e4-54d40d4ba1bc'
    assert options == {'session': session}
    state = Path.cwd().resolve()
    assert state.name == session and state.parent.name == '.state'
    # The listener owns InstanceLock. SQLite BEGIN IMMEDIATE in drain() serializes
    # this change with its outbox writes; no listener/task state is reset.
    report = drain(state, lambda _: nullcontext())
    if report['backup']:
        report['backup'] = Path(report['backup']).name
    report['pending_at_commit'] = report.pop('pending')
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
