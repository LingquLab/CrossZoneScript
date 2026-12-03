"""Green-local password SSH access; credentials decrypt only in process memory."""
import base64
import ctypes
from ctypes import wintypes
import hashlib
import json
from pathlib import Path
import tempfile
import threading

import paramiko
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

STATE = Path(tempfile.gettempdir()) / 'tilexr-validation-f0e03742/benchmark-newhosts-768m7k-1'
TARGETS = ('141.62.19.18', '141.62.19.63')
_lock = threading.Lock()


def credentials():
    class Blob(ctypes.Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]
    crypt = ctypes.windll.crypt32
    crypt.CryptUnprotectData.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    crypt.CryptUnprotectData.restype = wintypes.BOOL
    kernel = ctypes.windll.kernel32
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    protected = (STATE / 'ephemeral-key.dpapi').read_bytes()
    buffer = ctypes.create_string_buffer(protected)
    source = Blob(len(protected), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    out = Blob()
    assert crypt.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(out))
    private = ctypes.string_at(out.pbData, out.cbData)
    kernel.LocalFree(out.pbData)
    key = serialization.load_der_private_key(private, password=None)
    envelope = base64.b64decode((STATE / 'credential-envelope.b64').read_text(), validate=True)
    data = key.decrypt(envelope, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    result = json.loads(data)
    assert set(result) == set(TARGETS)
    return result


class TaskHostPolicy(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, client, hostname, key):
        path = STATE / 'known_hosts'
        with _lock:
            known = paramiko.HostKeys()
            if path.is_file():
                known.load(str(path))
            if hostname in known:
                assert key.get_name() in known[hostname] and known[hostname][key.get_name()] == key, 'SSH host key changed'
            else:
                known.add(hostname, key.get_name(), key)
                known.save(str(path))
            client.get_host_keys().add(hostname, key.get_name(), key)


def connect(host):
    assert host in TARGETS
    client = paramiko.SSHClient()
    client.load_system_host_keys()
    client.set_missing_host_key_policy(TaskHostPolicy())
    with _lock:
        password = credentials()[host]
    try:
        client.connect(host, port=22, username='root', password=password, timeout=10, banner_timeout=10, auth_timeout=12, allow_agent=False, look_for_keys=False)
    except Exception:
        client.close()
        raise
    return client


def execute(host, code, label, timeout=65):
    compile(code, 'native operational script', 'exec')
    client = connect(host)
    try:
        stdin, stdout, stderr = client.exec_command('python3 -', timeout=timeout)
        stdin.write(code)
        stdin.flush()
        stdin.channel.shutdown_write()
        raw_out, raw_err = stdout.read(), stderr.read()
        exit_code = stdout.channel.recv_exit_status()
        (STATE / (label + '-' + host + '.stdout')).write_bytes(raw_out)
        (STATE / (label + '-' + host + '.stderr')).write_bytes(raw_err)
        row = {'host': host, 'exit': exit_code}
        if exit_code == 0:
            row['result'] = json.loads(raw_out)
        else:
            row['error_class'] = 'REMOTE_COMMAND_FAILED'
            row['stderr_bytes'] = len(raw_err)
        return row
    finally:
        client.close()
