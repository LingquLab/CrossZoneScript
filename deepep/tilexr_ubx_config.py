"""Keep TileXR UBX deployment identities separate from the DeepEP runs."""
import pathlib
import common
SHA='d54f5ef206e8f980e1a9afd6ae9b0c7c8d7763d3'
RUNTIME='0797410beab1da40800611affc9c512cd42525ba'
BASE=common.BASE+'/tilexr-ubx-'+SHA[:12]
ARTIFACTS=pathlib.Path(r'D:\7_server_check\crose-zone\TileXR-UBX-d54f5ef206e8')
def configure():
    common.LOGS=pathlib.Path.cwd()/'tilexr-d54-logs'
