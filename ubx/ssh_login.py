"""Use the deployment identity specified for the replacement green computer."""
import hashlib
import pathlib
import socket


SELECTED_GREEN = '6280c6319e67'


def green_id():
    identity = socket.gethostname() + '\n' + str(pathlib.Path.cwd().resolve())
    return hashlib.sha256(identity.encode()).hexdigest()[:12]


def is_selected_green():
    return green_id() == SELECTED_GREEN


def ssh_options():
    common = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
              '-o', 'StrictHostKeyChecking=accept-new']
    if is_selected_green():
        # The user selected the original computer and its existing SSH setup.
        return common
    key = pathlib.Path.home() / '.ssh/id_ed25519_deploy'
    assert key.is_file(), 'Expected login key .ssh/id_ed25519_deploy is missing'
    return ['-i', key.as_posix(), '-o', 'IdentitiesOnly=yes', *common]
