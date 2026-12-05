"""在八台节点上构建每个 AIV 使用一个六端口 jetty 的 URMA benchmark。"""

from pathlib import Path

import grouped_write_batch_0f07cdb_build as build


PIN = "5b04bd2c51c23e674c10e9906e2676aab3fda79d"
JOB = f"/var/tmp/tilexr-urma-6port-3jetty-{PIN[:7]}"
STAGE = Path.cwd() / f"urma-64clos-batch-build-{PIN[:7]}"


if __name__ == "__main__":
    build.PIN, build.JOB, build.STAGE = PIN, JOB, STAGE
    raise SystemExit(build.main())
