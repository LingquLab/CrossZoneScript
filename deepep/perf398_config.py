"""Reuse the last candidate environment for the requested rapid retest."""
import pathlib
import common
SHA = '398d06a2311471054c2604c033ec8e13c5bfa201'
BASE = common.BASE + '/latest-a83011cb7e8a'
GIDS = {'90.90.93.83': 2, '90.90.93.86': 1}
def configure():
    common.SHA = SHA
    common.BASE = BASE
    common.ARTIFACTS = pathlib.Path(r'D:\7_server_check\crose-zone\DeepEP-quick-398d06a')
    common.LOGS = pathlib.Path.cwd() / 'quick-398d06a-logs'
