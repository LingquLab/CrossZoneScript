"""Read candidate single-dispatch attempt evidence without repeating device work."""
import json
import pathlib

from common import ARTIFACTS, BASE, HOSTS, emit, remote_python, scp
from candidate_postreset_test import RUN_NAME

template = pathlib.Path(__file__).with_name("baseline_remote_evidence.py").read_text(encoding="utf-8")
code = template.replace("ubx_bs32_ep32_baseline_perf_03", RUN_NAME).replace("baseline-perf", "candidate-postreset")
compile(code, "candidate_postreset_evidence.py", "exec")
source = ARTIFACTS / "candidate_postreset_evidence.py"
source.write_text(code, encoding="utf-8")
for host in HOSTS:
    suffix = host.rsplit(".", 1)[1]
    scp(host, source, BASE + "/ops/candidate_postreset_evidence.py", "candidate-postreset-evidence-script-" + suffix)
    output = remote_python(host, "candidate_postreset_evidence.py", "candidate-postreset-evidence-" + suffix, 60)
    for line in output.splitlines():
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                emit({"host": host, **value})
        except ValueError:
            pass
