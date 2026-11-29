"""Read baseline saved evidence only; do not rerun the test."""
import json
import pathlib

import baseline_config

baseline_config.configure()
from common import BASE, HOSTS, emit, remote_python, scp

source = pathlib.Path(__file__).with_name("baseline_remote_evidence.py")
for host in HOSTS:
    suffix = host.rsplit(".", 1)[1]
    scp(host, source, BASE + "/ops/baseline_remote_evidence.py", "baseline-evidence-script-" + suffix)
    output = remote_python(host, "baseline_remote_evidence.py", "baseline-test-evidence-" + suffix, 60)
    for line in output.splitlines():
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                emit({"host": host, **value})
        except ValueError:
            pass
