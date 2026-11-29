"""Reuse the last candidate environment for the requested rapid retest."""
import pathlib
import common
SHA = '31a9644a669858c2dfbe83d9b72964fb732f76d6'
BASE = common.BASE + '/latest-a83011cb7e8a'
GIDS = {'90.90.93.83': 2, '90.90.93.86': 1}
def configure():
    common.SHA = SHA
    common.BASE = BASE
    common.ARTIFACTS = pathlib.Path(r'D:\7_server_check\crose-zone\DeepEP-quick-31a9644')
    common.LOGS = pathlib.Path.cwd() / 'quick-31a9644-logs'
