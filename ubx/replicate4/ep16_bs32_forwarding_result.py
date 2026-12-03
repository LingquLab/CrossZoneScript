"""Read the saved BS32 full-profile result and compare sender bandwidth."""
import argparse
import json
from pathlib import Path

from ep16_forwarder_comparison import REFERENCE, REFERENCE_EVENTS, bandwidth


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_bytes())
    root = Path(args["destination"])
    bs = 32
    saved = json.loads((root / "bs32.json").read_bytes())
    assert saved["passed"] and saved["bs"] == bs and saved["profile_mode"] == "full"
    assert saved["revision"] == args["revision"]
    current = bandwidth(saved["host"], saved["revision"], 16, {bs: saved["event_count"]})[str(bs)]
    reference = bandwidth(saved["host"], REFERENCE, 40, {bs: REFERENCE_EVENTS[bs]})[str(bs)]
    assert (current["remote_rows"], current["all_rows"]) == (reference["remote_rows"], reference["all_rows"])
    print(json.dumps(dict(bs=bs, revision=saved["revision"], rank_us=round(saved["rank_mean_us"], 3),
                          round_max_p95_us=round(saved["round_rank_max_p95_us"], 3),
                          sender16=current["stages"][0], sender40=reference["stages"][0]),
                     separators=(",", ":")))


if __name__ == "__main__":
    main()
