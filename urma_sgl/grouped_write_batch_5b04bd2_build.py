"""在八台节点上构建每个 AIV 使用一个六端口 jetty 的 URMA benchmark。"""

from pathlib import Path

import grouped_write_batch_0f07cdb_build as build


if __name__ == "__main__":
    build.PIN = "5b04bd2c51c23e674c10e9906e2676aab3fda79d"
    build.JOB = f"/var/tmp/tilexr-urma-6port-3jetty-{build.PIN[:7]}"
    build.STAGE = Path.cwd() / f"urma-64clos-batch-build-{build.PIN[:7]}"
    raise SystemExit(build.main())
