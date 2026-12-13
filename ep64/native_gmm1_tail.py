"""Measure advancing the partial routed GMM1 wave against R27 and URMA V0."""
import argparse
from pathlib import Path

from native_send_lookahead import main, make_plan


def gmm1_tail_plan(cluster):
    plan, historical, candidate = make_plan(
        cluster, run="native-gmm1-tail-0ccc470-r32", sha="0ccc470455da317182c4a1e00ea756eebc6e876a",
        label="gmm1-tail-native-mte", port=39211,
        archive="5359241a43155a5f99323a1af028a1e79adcdd540b374d78549ae67212e8e623",
        kernel="de454a4116695ebdfa8051d5316b724fb6b4e6394144e2e26b18610a86ea02b6")
    controls = [historical, *plan["timer_routes"], *plan["extra_timer_cases"]]
    plan["scheduler_headers"] = {
        case["kernel_sha256"]: "5e71477f3d1ac2c93df6dab99742e3ee946765492f1a185d558f108071fb7ba7"
        for case in controls if case["kernel_sha256"] != candidate["kernel_sha256"]}
    plan["scheduler_headers"][candidate["kernel_sha256"]] = "b4b136e9c4039096c71661dc341ec8e560dd6f39f180934a8c5f3a86c59329d8"
    return plan, historical, candidate


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    main(parser.parse_args().args_file.parent, gmm1_tail_plan,
         predecessor="ep64-native-shard-poll-60e8fd9-r31", prefetch_enabled=False)
