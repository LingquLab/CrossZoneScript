"""使用 a68c176 构建产物执行指定的 hidden 矩阵。"""

from pathlib import Path

import grouped_write_batch_0f07cdb_build as build
import grouped_write_batch_run as batch


if __name__ == "__main__":
    batch.PIN, batch.JOB = build.PIN, build.JOB
    batch.build_mod.STAGE = build.STAGE
    batch.STAGE = Path.cwd() / f"urma-64clos-batch-{build.PIN[:7]}-run"
    raise SystemExit(batch.main())
