#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""串行重试四台 Pod 的现有认证方式，保留方法名，不输出认证材料。"""
import json
from pathlib import Path
from pod_common import connect, credentials


def run():
    import paramiko
    hosts, user, _ = credentials()
    rows = []
    for index in (0, 4, 5, 7):
        row = {'node': index, 'authenticated': False}
        try:
            with connect(index):
                row.update(authenticated=True, method='password')
        except Exception as exc:
            row['password_error'] = type(exc).__name__
        if not row['authenticated']:
            client = paramiko.SSHClient()
            known = Path.home() / '.ssh' / 'known_hosts'
            if known.exists():
                client.load_host_keys(str(known))
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            try:
                client.connect(hosts[index], username=user, look_for_keys=True, allow_agent=True,
                               timeout=10, banner_timeout=10, auth_timeout=30)
                row.update(authenticated=True, method='existing_key')
            except Exception as exc:
                row['key_error'] = type(exc).__name__
            finally:
                client.close()
        rows.append(row)
    (Path.cwd() / 'urma-bench' / 'first48-auth.json').write_text(json.dumps(rows), encoding='utf-8')
    return rows
