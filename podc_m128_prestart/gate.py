"""Wait after imports and before any worker NPU initialization."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time


def wait(npu, root, run, timeout=2600, interval=.05):
    assert not npu.is_initialized(), 'Worker initialized NPU before start gate'
    rank = int(os.environ['RANK'])
    node = rank // 8
    folder = Path(root) / 'results' / run
    folder.mkdir(parents=True, exist_ok=True)
    ready = dict(rank=rank, run_id=run, pid=os.getpid(), npu_initialized=False,
                 ready_at_utc=datetime.now(timezone.utc).isoformat())
    path = folder / f'rank{rank:04d}-cpu-ready.json'
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(ready))
    temporary.replace(path)
    started = time.monotonic()
    while True:
        if (folder / 'abort-request.json').exists():
            raise RuntimeError('Prestart cancelled before NPU initialization')
        signal = folder / f'node{node}-start.json'
        if signal.exists():
            permit = json.loads(signal.read_text())
            assert permit['run_id'] == run and permit['node'] == node
            assert permit['resource_gate_passed'] is True
            assert not npu.is_initialized(), 'NPU initialized while waiting'
            ready['released_at_utc'] = datetime.now(timezone.utc).isoformat()
            (folder / f'rank{rank:04d}-released.json').write_text(json.dumps(ready))
            return
        if time.monotonic() - started >= timeout:
            raise TimeoutError('CPU worker start gate timed out')
        time.sleep(interval)
