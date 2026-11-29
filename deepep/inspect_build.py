"""Collect saved build facts only; never relaunch a build or install."""
import json

from common import HOSTS, emit, remote_python


for host in HOSTS:
    text = remote_python(host, "remote_evidence.py", "read-build-evidence-" + host.rsplit(".", 1)[1], 40)
    for line in text.splitlines():
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                emit({"host": host, **value})
        except ValueError:
            pass
