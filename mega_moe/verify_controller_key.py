"""Verify the actual task SSH helper uses the enrolled controller key."""
import json
import logging
from pathlib import Path
import sys
from pod_common import connect
logging.disable(logging.CRITICAL)
sys.path.insert(0, str(Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8' / 'urma-bench/ssh-deps'))
with connect(0) as client:
    stdin, out, err = client.exec_command('printf TASK_KEY_AUTH_OK', timeout=10)
    stdin.close()
    raw, errors = out.read(100), err.read(100)
    assert out.channel.recv_exit_status() == 0 and raw == b'TASK_KEY_AUTH_OK' and not errors
print(json.dumps({'task_helper_publickey_login': True, 'npu_work_started': False}))
