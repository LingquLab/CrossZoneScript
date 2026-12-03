"""Build and run the pinned single-host mixed-send bandwidth suite after EP16."""

import hashlib
import json
import logging
import os
from pathlib import Path
import shlex
import sys
import uuid

import paramiko

from deploy import REMOTE_ROOT, connect, run, stage_host
from dpapi import dpapi_transform
from launch_bench import DEPLOYMENT, SSH_OPTIONS, TOPOLOGY_DIRS
from resume_deploy import FIRST, SECOND
from source_bundle import prepare

REVISION = "a6e06416dc6650d2668cb7bcc25cd95ddf420a09"
BRANCH = "codex/combine-ht-mixed-send"
ROOT = Path(__file__).resolve().parent
MIXED_COMMAND = r"""
set -eo pipefail
cd "$1"
test "$(cat revision.txt)" = "$2"
source /usr/local/Ascend/cann-9.2.0/set_env.sh >mixed-cann.log 2>&1
python3 prepare_rootinfo.py "$3" >mixed-rootinfo.log 2>&1
export TILEXR_UDMA_ROOTINFO_PATH="$PWD/udma-rootinfo-clos.json"
binary="$PWD/build/src/moonep/combine_ht/tilexr_combine_ht_test"
if ! python3 source/tests/moonep_combine_ht/bench_send.py --mixed \
    --binary "$binary" --output "$PWD/mixed-results" --bytes 67108864 --wqe-bytes 65536 \
    --weights 4 3 1 --devices 0 1 2 3 4 5 6 7 >mixed-results.log 2>&1; then
    printf 'stage=mixed_bench_failed\n'
    cut -c1-260 mixed-results.log | tail -n8
    for path in mixed-results/*/*/server-0/rank-0.log; do
        if [[ -f "$path" ]]; then
            grep -Ei 'error|failed|507035|completion|mismatch|requires' "$path" | cut -c1-260 | head -n5 || true
        fi
    done
    exit 6
fi
python3 - <<'PY'
import csv
import json
from pathlib import Path

root = Path("mixed-results")
manifest = json.loads((root / "manifest.json").read_text())
ids = ["mixed-8-8-8", "mixed-8-16-8", "mixed-8-16-16"]
expected = {(rank, iteration) for rank in range(8) for iteration in range(20)}
assert manifest["weights"] == [4, 3, 1] and manifest["bytes_per_rank"] == 67108864
assert [case["case_id"] for case in manifest["cases"]] == ids
assert set(manifest["representative_cases"].values()) == set(ids)
summaries = {}
for case in ids:
    performance = root / case / "performance"
    with (performance / "raw_rounds.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == len(expected)
    assert {(int(row["rank"]), int(row["round"])) for row in rows} == expected
    assert len(list((root / case / "profile_typical").glob("capture.rank*.round0.records"))) == 8
    summaries[case] = json.loads((performance / "summary.json").read_text())
print(json.dumps({"revision": Path("revision.txt").read_text().strip(), "output": str(root.resolve()),
                  "bytes_per_rank": manifest["bytes_per_rank"], "weights": manifest["weights"],
                  "summary": summaries, "profiles": manifest["representative_cases"]}))
PY
"""


def main(revision=REVISION, branch=BRANCH, command_script=MIXED_COMMAND, label="mixed"):
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    step = "credentials"
    try:
        secret = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
        credentials = json.loads(dpapi_transform(secret.read_bytes(), encrypt=False))
        step = "source_bundle"
        stage = Path.cwd() / f"{label}-deploy-{uuid.uuid4().hex[:10]}"
        stage.mkdir()
        archive, status = prepare(ROOT / "build.sh", stage, revision=revision, branch=branch,
                                  support=(ROOT / "prepare_rootinfo.py",))
        if archive is None:
            print(json.dumps(status), file=sys.stderr)
            return 1
        deployment = f"{REMOTE_ROOT}/{stage.name}"
        step = "build"
        result = stage_host(FIRST, credentials[FIRST], archive, hashlib.sha256(archive).hexdigest(), deployment)
        if result["status"] != "built":
            print(json.dumps(result), file=sys.stderr)
            return 1
        step = "run_mixed"
        source = f"{DEPLOYMENT}/{TOPOLOGY_DIRS[FIRST]}/generated-rootinfo.json"
        command = shlex.join(["timeout", "-k", "15s", "5400s", "bash", "-c", command_script,
                              "--", deployment, revision, source])
        try:
            client = connect(FIRST, credentials[FIRST])
        except (OSError, paramiko.SSHException):
            client = connect(SECOND, credentials[SECOND])
            command = shlex.join(["ssh", *SSH_OPTIONS, FIRST, command])
        with client:
            status, output = run(client, command, 5440)
        print(output.strip(), file=sys.stderr if status else sys.stdout)
        return int(bool(status))
    except (OSError, ValueError, KeyError, RuntimeError, paramiko.SSHException) as error:
        print(json.dumps({"stage": step, "error": type(error).__name__}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
