"""Fetch bounded test evidence only, without replaying any device operation."""
import json
import pathlib

from common import BASE, HOSTS, emit, remote_python, scp


source = pathlib.Path(__file__).parent / "remote_test_evidence.py"
for host in HOSTS:
    suffix = host.rsplit(".", 1)[1]
    scp(host, source, BASE + "/ops/remote_test_evidence.py", "upload-test-evidence-node" + suffix)
    output = remote_python(host, "remote_test_evidence.py", "read-test-evidence-node" + suffix, 60)
    for line in output.splitlines():
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                emit({"host": host, **value})
        except ValueError:
            pass
