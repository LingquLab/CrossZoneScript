"""Inspect attempt 002 only, without starting any test workload."""
import json
import pathlib

from common import BASE, HOSTS, emit, remote_python, scp


def main(entry="remote_gloo_evidence.py"):
    scripts = pathlib.Path(__file__).parent
    for host in HOSTS:
        suffix = host.rsplit(".", 1)[1]
        for name in ("remote_test_evidence.py", entry):
            scp(host, scripts / name, BASE + "/ops/" + name, "upload-test-evidence-" + name + suffix)
        output = remote_python(host, entry, "read-test-evidence-node" + suffix, 60)
        for line in output.splitlines():
            try:
                value = json.loads(line)
                if isinstance(value, dict):
                    emit({"host": host, **value})
            except ValueError:
                pass


if __name__ == "__main__":
    main()
