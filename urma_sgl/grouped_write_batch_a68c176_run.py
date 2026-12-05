"""使用 a68c176 构建产物依次测试 FP8+scale 和 BF16。"""

import argparse
import json
from pathlib import Path
import sys
import time

import grouped_write_batch_0f07cdb_build as build
import grouped_write_batch_run as batch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    return run_formats(args)


def run_formats(args, artifacts=build):
    batch.PIN, batch.JOB = artifacts.PIN, artifacts.JOB
    batch.build_mod.STAGE = artifacts.STAGE
    deadline = time.monotonic() + int(args.get("budget_seconds", 172800))
    exit_codes = {}
    for dtype, fp8 in (("fp8_scale", True), ("bf16", False)):
        batch.STAGE = Path.cwd() / f"urma-64clos-batch-{artifacts.PIN[:7]}-{dtype}-run"
        remaining = max(0, int(deadline - time.monotonic()))
        exit_codes[dtype] = batch.run_batch({**args, "write_fp8_scale": fp8, "budget_seconds": remaining})
    ok = all(code == 0 for code in exit_codes.values())
    print(json.dumps({"exit_codes": exit_codes}, separators=(",", ":")),
          file=sys.stdout if ok else sys.stderr, flush=True)
    return int(not ok)


if __name__ == "__main__":
    raise SystemExit(main())
