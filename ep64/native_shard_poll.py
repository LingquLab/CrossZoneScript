"""Compare short-circuited native send readiness with R27 and the URMA reference."""
import argparse
from functools import partial
from pathlib import Path

from native_send_lookahead import main, make_plan


shard_poll_plan = partial(
    make_plan, run="native-shard-poll-60e8fd9-r31", sha="60e8fd96dc31d0ca9877815cda83d44821c9fa21",
    label="shard-poll-native-mte", port=39181,
    archive="9e393663fb68127f58775c4d095d6693619cdad85b17742ff8b81b4d305e4fcd",
    kernel="7ac76d546572267a5d6ecabf4285aa72dc37e304980d147b07543beeb309adae")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    main(parser.parse_args().args_file.parent, shard_poll_plan,
         predecessor="ep64-last-block-mte-and-split-176b6c9", prefetch_enabled=False)
