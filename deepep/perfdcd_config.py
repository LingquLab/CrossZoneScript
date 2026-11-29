"""Reuse the last candidate environment for the requested rapid retest."""
import pathlib
import common
SHA = 'dcd2752567d0b6611ce43ba4802f639b2f3b4b82'
BASE = common.BASE + '/latest-a83011cb7e8a'
GIDS = {'90.90.93.83': 2, '90.90.93.86': 1}
def configure():
    common.SHA = SHA
    common.BASE = BASE
    common.ARTIFACTS = pathlib.Path(r'D:\7_server_check\crose-zone\DeepEP-quick-dcd2752')
    common.LOGS = pathlib.Path.cwd() / 'quick-dcd2752-logs'
