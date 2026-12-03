"""Measure pure Fullmesh and pure CLOS on the same eight-device node."""

from mixed_suite import main

REVISION = "6a054be37c43dd7da4aa76f9f7868cc87d675366"
BRANCH = "codex/fullmesh-bandwidth-1fe52041"
COMMAND = r"""
set -eo pipefail
cd "$1"
test "$(cat revision.txt)" = "$2"
source /usr/local/Ascend/cann-9.2.0/set_env.sh >bandwidth-cann.log 2>&1
python3 prepare_rootinfo.py "$3" >bandwidth-rootinfo.log 2>&1
export TILEXR_UDMA_ROOTINFO_PATH="$PWD/udma-rootinfo-clos.json"
export TILEXR_UDMA_SHARED_QP_COUNT=16 TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT=8
binary="$PWD/build/src/moonep/combine_ht/tilexr_combine_ht_test"
for mode in fullmesh clos; do
    if ! python3 source/tests/moonep_combine_ht/bench_send.py --mixed "--$mode-only" \
        --binary "$binary" --output "$PWD/$mode-results" --bytes 67108864 --wqe-bytes 65536 \
        --devices 0 1 2 3 4 5 6 7 >"$mode-results.log" 2>&1; then
        printf 'stage=%s_failed directory=%s\n' "$mode" "$PWD"
        tail -n6 "$mode-results.log" | cut -c1-260
        for log in "$mode-results"/*/*/server-0/rank-0.log; do
            if [[ -f "$log" ]]; then
                grep -Ei 'error|failed|507035|completion|mismatch|requires' "$log" | cut -c1-260 | head -n4 || true
            fi
        done
        exit 6
    fi
done
python3 - <<'PY'
import csv
import json
from pathlib import Path

summary = {}
planned = {"fullmesh": ("mixed-8-0-0", [1, 0, 0]), "clos": ("mixed-0-16-8", [0, 3, 1])}
expected = {(rank, round_id) for rank in range(8) for round_id in range(20)}
for mode, (case, weights) in planned.items():
    output = Path(f"{mode}-results")
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["weights"] == weights
    assert (manifest["bytes_per_rank"], manifest["wqe_bytes"], manifest["warmup"], manifest["rounds"]) == (67108864, 65536, 5, 20)
    assert [entry["case_id"] for entry in manifest["cases"]] == [case]
    performance = output / case / "performance"
    with (performance / "raw_rounds.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == len(expected)
    assert {(int(row["rank"]), int(row["round"])) for row in rows} == expected
    assert len(list((output / case / "profile_typical").glob("capture.rank*.round0.records"))) == 8
    summary[mode] = json.loads((performance / "summary.json").read_text())
    summary[mode].update(rank_samples=len(rows), weights=weights, case=case, output=str(output.resolve()))
print(json.dumps({"revision": Path("revision.txt").read_text().strip(), "config": manifest["bytes_per_rank"], "summary": summary}))
PY
"""

if __name__ == "__main__":
    raise SystemExit(main(REVISION, BRANCH, COMMAND, "pure-bandwidth"))
