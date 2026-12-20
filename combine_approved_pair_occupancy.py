"""Check only the two host pairs authorized for this Combine benchmark."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import sys
import combine_ep16_wait as occupancy

PAIRS = (('7.248.102.61', '7.248.102.62'),
         ('7.248.102.63', '7.248.102.64'))


def main():
    hosts = tuple(host for pair in PAIRS for host in pair)
    with ThreadPoolExecutor(max_workers=4) as pool:
        states = list(pool.map(occupancy.wait_host, hosts))
    by_host = {item['host']: item for item in states}
    available = [list(pair) for pair in PAIRS
                 if all(by_host[host].get('safe_to_use') is True for host in pair)]
    result = {'status': 'PASS' if available else 'BLOCKED',
              'available_pairs': available, 'read_only': True,
              'npu_launched': False, 'hosts': states}
    Path('combine-approved-pair-occupancy.json').write_text(
        json.dumps(result, indent=2), encoding='utf-8')
    compact = {'status': result['status'], 'available_pairs': available,
               'read_only': True, 'npu_launched': False, 'hosts': []}
    for item in states:
        compact['hosts'].append({
            'host': item['host'], 'status': item.get('status', 'indeterminate'),
            'safe_to_use': item.get('safe_to_use', False),
            'devices': item.get('devices', []), 'wait': item.get('wait'),
            'error': item.get('error')})
    print(json.dumps(compact, sort_keys=True),
          file=sys.stdout if available else sys.stderr)
    return 0 if available else 1


if __name__ == '__main__':
    sys.exit(main())
