"""Inspect saved GID-corrected test results without repeating execution."""
import json
import pathlib

import latest_config

latest_config.configure()
from common import ARTIFACTS, BASE, HOSTS, emit, remote_python, scp

RUN_NAME = "ubx_bs32_ep32_a83011c_gid_perf_09"
template = pathlib.Path(__file__).with_name("baseline_remote_evidence.py").read_text(encoding="utf-8")
code = template.replace("ubx_bs32_ep32_baseline_perf_03", RUN_NAME).replace("baseline-perf", "latest-perf")
compile(code, "latest_perf_evidence.py", "exec")
source = ARTIFACTS / "latest_perf_evidence.py"
source.write_text(code, encoding="utf-8")
for host in HOSTS:
    suffix = host.rsplit(".", 1)[1]
    scp(host, source, BASE + "/ops/latest_perf_evidence.py", "latest-perf-evidence-script-" + suffix)
    output = remote_python(host, "latest_perf_evidence.py", "latest-perf-evidence-" + suffix, 60)
    for line in output.splitlines():
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                emit({"host": host, **value})
        except ValueError:
            pass
