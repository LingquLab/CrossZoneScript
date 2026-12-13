"""Compare one spare Linear1 block with R27 and pinned URMA on the same EP64 fleet."""
import argparse
from pathlib import Path

from native_send_lookahead import main, make_plan


def wave_plan(cluster):
    plan, historical, candidate = make_plan(
        cluster, run="native-gmm2-wave-ce6dcae-r30", sha="ce6dcae472c5c31da96e90d69d3acf17c9e73ba3",
        label="gmm2-wave-native-mte", port=39111,
        archive="1eeb4c856e9acbb03b6d8039f55efda10ba96f9189e040816274f203c5190c1b",
        kernel="7ea6c4c1122806fc8702ebbb36a4de53cff5e7ae92ed6346b800d4fe3b53cb1e")
    controls = [historical, *plan["timer_routes"], *plan["extra_timer_cases"]]
    plan["scheduler_headers"] = {
        case["kernel_sha256"]: "5e71477f3d1ac2c93df6dab99742e3ee946765492f1a185d558f108071fb7ba7"
        for case in controls if case["kernel_sha256"] != candidate["kernel_sha256"]}
    plan["scheduler_headers"][candidate["kernel_sha256"]] = "7271e7b0dec0f2e098f84f3a2cd9b68971f57293565c8f552c7ae7a29112d0cb"
    return plan, historical, candidate


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    main(parser.parse_args().args_file.parent, wave_plan, predecessor="ep64-native-send-first-da7e1e8-r29",
         prefetch_enabled=False)
