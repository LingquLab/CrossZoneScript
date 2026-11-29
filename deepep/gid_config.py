"""Task-local runtime settings for the explicitly requested per-host GID correction."""
import pathlib

import common

ORIGINAL_BASE = common.BASE
BASE = ORIGINAL_BASE + "/gid-corrected-43c2426"
GIDS = {"90.90.93.83": 2, "90.90.93.86": 1}


def configure():
    common.BASE = BASE
    common.LOGS = pathlib.Path.cwd() / "gid-corrected-logs"
