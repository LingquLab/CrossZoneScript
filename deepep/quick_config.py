"""Reuse the last candidate environment for the requested rapid retest."""
import pathlib
import common
SHA = '83e4ce0225c33949426ad562b695d26d79d115ed'
BASE = common.BASE + '/latest-a83011cb7e8a'
GIDS = {'90.90.93.83': 2, '90.90.93.86': 1}
def configure():
    common.SHA = SHA
    common.BASE = BASE
    common.ARTIFACTS = pathlib.Path(r'D:\7_server_check\crose-zone\DeepEP-quick-83e4ce0')
    common.LOGS = pathlib.Path.cwd() / 'quick-83e4ce0-logs'
