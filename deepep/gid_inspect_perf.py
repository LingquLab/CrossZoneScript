"""Inspect saved GID-corrected test results without repeating execution."""
import json
import pathlib

import gid_config

gid_config.configure()
from common import ARTIFACTS, BASE, HOSTS, emit, remote_python, scp

RUN_NAME = "ubx_bs32_ep32_silentemotion_gid_perf_08"
template = pathlib.Path(__file__).with_name("baseline_remote_evidence.py").read_text(encoding="utf-8")
code = template.replace("ubx_bs32_ep32_baseline_perf_03", RUN_NAME).replace("baseline-perf", "gid-perf")
compile(code, "gid_perf_evidence.py", "exec")
source = ARTIFACTS / "gid_perf_evidence.py"
source.write_text(code, encoding="utf-8")
for host in HOSTS:
    suffix = host.rsplit(".", 1)[1]
    scp(host, source, BASE + "/ops/gid_perf_evidence.py", "gid-perf-evidence-script-" + suffix)
    output = remote_python(host, "gid_perf_evidence.py", "gid-perf-evidence-" + suffix, 60)
    for line in output.splitlines():
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                emit({"host": host, **value})
        except ValueError:
            pass
