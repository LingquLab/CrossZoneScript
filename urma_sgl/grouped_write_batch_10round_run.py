"""使用 10+10 轮批处理 Host 执行指定 hidden 矩阵。"""

from pathlib import Path

import grouped_write_batch_10round_build as build
import grouped_write_batch_run as batch


if __name__ == "__main__":
    batch.PIN, batch.JOB = build.PIN, build.JOB
    batch.build_mod.STAGE = build.STAGE
    batch.STAGE = Path.cwd() / "urma-64clos-batch-10round-run"
    raise SystemExit(batch.main())
