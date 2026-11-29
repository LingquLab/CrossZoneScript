"""Configure helpers for the separately checked-out lueelu baseline."""
import pathlib

import common

SHA = "433ecd2a25a34c82fd4f77668c4f722dace03cfe"
OLD_SHA = common.SHA
OLD_BASE = common.BASE
OLD_ARTIFACTS = common.ARTIFACTS
BASE = OLD_BASE + "/lueelu-" + SHA[:12]


def configure():
    common.SHA = SHA
    common.BASE = BASE
    common.REPO = pathlib.Path(r"D:\7_server_check\crose-zone\DeepEP-lueelu-roce-20261129")
    common.ARTIFACTS = common.REPO.parent / ("DeepEP-test-" + SHA[:12])
    common.LOGS = pathlib.Path.cwd() / "lueelu-logs"
