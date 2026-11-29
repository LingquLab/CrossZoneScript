"""Configure helpers for the latest pinned candidate."""
import pathlib

import common

SHA = "a83011cb7e8a705d6cf815ca4fbda091851b04cf"
GIDS = {"90.90.93.83": 2, "90.90.93.86": 1}
OLD_SHA = common.SHA
OLD_BASE = common.BASE
OLD_ARTIFACTS = common.ARTIFACTS
BASE = OLD_BASE + "/latest-" + SHA[:12]


def configure():
    common.SHA = SHA
    common.BASE = BASE
    common.REPO = pathlib.Path(r"D:\7_server_check\crose-zone\DeepEP-latest-a83011c")
    common.ARTIFACTS = common.REPO.parent / ("DeepEP-test-" + SHA[:12])
    common.LOGS = pathlib.Path.cwd() / "latest-a83011c-logs"
