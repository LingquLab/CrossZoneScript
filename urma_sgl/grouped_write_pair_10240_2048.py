"""复用 5+5 轮 Host，连续执行 hidden=10240 和 2048 的 WRITE 矩阵。"""

from pathlib import Path

import grouped_write_pair as pair
import grouped_write_sweep as base


HIDDEN_SIZES = (10240, 2048)
STAGE = Path.cwd() / "urma-64clos-write-pair-10240-2048-5round"


if __name__ == "__main__":
    pair.HIDDEN_SIZES = HIDDEN_SIZES
    base.PIN, base.JOB = pair.PIN, pair.JOB
    base.STAGE, base.SOURCE_STAGE = STAGE, pair.STAGE
    base.HIDDEN_SIZES = HIDDEN_SIZES
    base.sweep = pair.run_pair
    raise SystemExit(base.main())
