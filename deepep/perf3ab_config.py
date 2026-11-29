"""Reuse the last candidate environment for the requested rapid retest."""
import pathlib
import common
SHA = '3ab09f5ee8fe0a6f189163e7ff580466e18677bf'
BASE = common.BASE + '/latest-a83011cb7e8a'
GIDS = {'90.90.93.83': 2, '90.90.93.86': 1}
def configure():
    common.SHA = SHA
    common.BASE = BASE
    common.ARTIFACTS = pathlib.Path(r'D:\7_server_check\crose-zone\DeepEP-quick-3ab09f5')
    common.LOGS = pathlib.Path.cwd() / 'quick-3ab09f5-logs'
