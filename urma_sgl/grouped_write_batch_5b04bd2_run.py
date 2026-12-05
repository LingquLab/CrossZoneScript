"""使用已构建的 5b04bd2 执行两种写入格式的 URMA 矩阵。"""

import argparse
import json
from pathlib import Path

import grouped_write_batch_5b04bd2_build as artifacts
from grouped_write_batch_a68c176_run import run_formats


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    return run_formats({**args, "six_port_qps": 16, "two_port_qps": 0}, artifacts)


if __name__ == "__main__":
    raise SystemExit(main())
