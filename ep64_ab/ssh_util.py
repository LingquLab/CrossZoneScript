#!/usr/bin/env python3
"""Read green-local Pod credentials and open bounded SSH connections without exposing secrets."""
from pathlib import Path
import re
import sys
import time


def load_paramiko():
    try:
        import paramiko
        return paramiko
    except ImportError:
        pass
    candidates = [
        Path.cwd() / "urma-bench" / "ssh-deps",
        Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8" / "urma-bench" / "ssh-deps",
    ]
    if Path.cwd().parent.exists():
        candidates.extend(sorted(Path.cwd().parent.glob("*/urma-bench/ssh-deps")))
    for path in candidates:
        if path.is_dir():
            s = str(path)
            if s not in sys.path:
                sys.path.insert(0, s)
            try:
                import paramiko
                return paramiko
            except ImportError:
                continue
    raise RuntimeError("PARAMIKO_NOT_FOUND")


def load_pod_credentials():
    raw = Path(r"D:\project\moegaMoePod\环境信息\环境信息.md").read_bytes()
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw.decode("gb18030")
    section, hosts, user, password = "", [], None, None
    for line in content.splitlines():
        line = line.strip()
        if "【" in line:
            section = line
        if "POD" not in section.upper():
            continue
        um = re.match(r"^(?:用户名|用户|账号|帐号|username)\s*[:：=]?\s*(\S+)\s*$", line, re.I)
        pm = re.match(r"^(?:密码|口令|password|passwd)\s*[:：=]?\s*(.+?)\s*$", line, re.I)
        if um:
            user = um.group(1)
        elif pm:
            password = pm.group(1)
        else:
            hosts.extend(re.findall(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])", line))
    if len(hosts) != 8 or len(set(hosts)) != 8 or not user or not password:
        raise ValueError("POD_CONFIG_VALIDATION_FAILED")
    return hosts, user, password


def ssh_connect(host_index, hosts=None, user=None, password=None, attempts=5):
    paramiko = load_paramiko()
    if hosts is None or user is None or password is None:
        hosts, user, password = load_pod_credentials()
    last_exc = None
    known = Path.home() / ".ssh" / "known_hosts"
    for attempt in range(1, max(1, attempts) + 1):
        for use_key in (False, True):
            client = paramiko.SSHClient()
            if known.exists():
                client.load_host_keys(str(known))
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            try:
                if use_key:
                    client.connect(
                        hosts[host_index],
                        username=user,
                        look_for_keys=True,
                        allow_agent=True,
                        timeout=10,
                        banner_timeout=15,
                        auth_timeout=30,
                    )
                else:
                    client.connect(
                        hosts[host_index],
                        username=user,
                        password=password,
                        look_for_keys=False,
                        allow_agent=False,
                        timeout=10,
                        banner_timeout=15,
                        auth_timeout=60,
                    )
                transport = client.get_transport()
                if transport is not None:
                    transport.set_keepalive(15)
                return client
            except Exception as exc:
                client.close()
                last_exc = exc
                if not isinstance(exc, paramiko.AuthenticationException):
                    break
        if attempt < attempts:
            time.sleep(min(12, 3 * attempt))
    raise last_exc
