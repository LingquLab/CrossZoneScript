"""Probe only temporary listeners on the two assigned hosts and retain route metadata."""
import concurrent.futures
import json
import pathlib
import re
import select
import socket
import subprocess
import sys
import time

alias, probe_id = sys.argv[1:]
assert alias in ('ma-0', 'ma-1') and re.fullmatch(r'network-[0-9a-f]{16}', probe_id)
directory = pathlib.Path.home() / 'work/tilexr_moonep_validation/network-checks' / probe_id
directory.mkdir(parents=True, exist_ok=True)
directory.chmod(0o700)
endpoints_path = directory / 'endpoints.json'
done_path = directory / 'client-done.json'
token = probe_id.encode()
if alias == 'ma-0':
    query = subprocess.run(['ip', '-j', '-4', 'addr', 'show'],
                           capture_output=True, text=True, timeout=5)
    assert query.returncode == 0
    candidates = []
    listeners = []
    accepted = []
    try:
        for interface in json.loads(query.stdout):
            name = interface['ifname']
            if not (name == 'eth0' or re.fullmatch(r'ens[01]f[0-3]', name)):
                continue
            for address in interface.get('addr_info', []):
                if address.get('family') != 'inet':
                    continue
                ip = address['local']
                listener = socket.socket()
                try:
                    listener.bind((ip, 0))
                    listener.listen(4)
                    listeners.append(listener)
                    candidates.append({'interface': name, 'address': ip,
                                       'port': listener.getsockname()[1]})
                except OSError:
                    listener.close()
        assert listeners
        assert not endpoints_path.exists(), 'Probe already exists'
        endpoints_path.write_text(json.dumps(candidates))
        deadline = time.monotonic() + 50
        while not done_path.exists() and time.monotonic() < deadline:
            readable, _, _ = select.select(listeners, [], [], 0.2)
            for listener in readable:
                with listener.accept()[0] as connection:
                    connection.settimeout(3)
                    data = bytearray()
                    while len(data) < len(token):
                        chunk = connection.recv(len(token) - len(data))
                        if not chunk:
                            break
                        data.extend(chunk)
                    if data == token:
                        connection.sendall(b'ok')
                        accepted.append(listener.getsockname()[0])
        result = {'alias': alias, 'probe_id': probe_id, 'candidates': candidates,
                  'accepted_addresses': accepted, 'client_completed': done_path.exists(),
                  'device_work_launched': False}
    finally:
        for listener in listeners:
            listener.close()
else:
    deadline = time.monotonic() + 40
    while not endpoints_path.exists():
        assert time.monotonic() < deadline, 'No listener manifest'
        time.sleep(0.2)
    candidates = json.loads(endpoints_path.read_text())

    def probe(candidate):
        item = dict(candidate)
        route = subprocess.run(['ip', '-j', 'route', 'get', item['address']],
                               capture_output=True, text=True, timeout=5)
        item['route_exit_code'] = route.returncode
        if route.returncode == 0:
            item['routes'] = [{key: value for key, value in entry.items()
                              if key in ('dev', 'prefsrc', 'gateway', 'src', 'table')}
                             for entry in json.loads(route.stdout)]
        try:
            with socket.create_connection((item['address'], item['port']), timeout=4) as connection:
                connection.settimeout(3)
                connection.sendall(token)
                item['connected'] = connection.recv(8) == b'ok'
        except OSError as error:
            item['connected'] = False
            item['error_type'] = type(error).__name__
            item['errno'] = error.errno
        return item

    with concurrent.futures.ThreadPoolExecutor(max_workers=9) as pool:
        attempts = list(pool.map(probe, candidates))
    result = {'alias': alias, 'probe_id': probe_id, 'attempts': attempts,
              'reachable_interfaces': [item['interface'] for item in attempts if item['connected']],
              'device_work_launched': False}
    done_path.write_text(json.dumps({'completed': True}))
(directory / (alias + '-result.json')).write_text(json.dumps(result, indent=2))
print(json.dumps(result))
