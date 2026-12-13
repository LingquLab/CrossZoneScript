"""Compare issuing a ready native MTE row before epilogue credit service with R27 and URMA."""
import argparse
from functools import partial
from pathlib import Path

from native_send_lookahead import main, make_plan


send_first_plan = partial(
    make_plan, run="native-send-first-da7e1e8-r29", sha="da7e1e8ad78908f09242f35bc53979d1fd8a12b0",
    label="send-first-native-mte", port=39081,
    archive="2e8bbcfd75ff2faf4f8274ad0d9849d909071f01b573b0fe9d25feb9e95edae3",
    kernel="eedfba2b455f40fab0ad1ad5d2edbe471959edb0fb640009bfe36cc02bd84b85")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    main(parser.parse_args().args_file.parent, send_first_plan,
         predecessor="ep64-native-send-lookahead-5399f93-r28", prefetch_enabled=False)
