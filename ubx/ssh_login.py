"""Use the deployment identity specified for the replacement green computer."""
import pathlib


def ssh_options():
    key = pathlib.Path.home() / '.ssh/id_ed25519_deploy'
    assert key.is_file(), 'Expected login key .ssh/id_ed25519_deploy is missing'
    return ['-i', key.as_posix(), '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes',
            '-o', 'ConnectTimeout=10', '-o', 'StrictHostKeyChecking=accept-new']
