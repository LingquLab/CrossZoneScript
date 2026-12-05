"""构建 e1da9cf，并在卡空闲后执行两种写入格式的矩阵。"""

import argparse
import json
from pathlib import Path

import grouped_write_batch_0f07cdb_build as build
from grouped_write_batch_a68c176_run import run_formats


PIN = "e1da9cff1155141be89fb5375595454e3260d15f"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    build.PIN = PIN
    build.JOB = f"/var/tmp/tilexr-urma-6port-3jetty-{PIN[:7]}"
    build.STAGE = Path.cwd() / f"urma-64clos-batch-build-{PIN[:7]}"
    if build.build_all(args):
        return 1
    return run_formats({**args, "two_port_qps": 0})


if __name__ == "__main__":
    raise SystemExit(main())
