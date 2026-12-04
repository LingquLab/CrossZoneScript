#!/usr/bin/env python3
"""读取绿色端 Pod 凭据并建立有界密码连接，凭据不写入日志或参数。"""
from pathlib import Path
import json
import re
import sys
import time


def credentials():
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


def connect(index):
    sys.path.insert(0, str(Path.cwd() / "urma-bench" / "ssh-deps"))
    import paramiko
    hosts, user, password = credentials()
    client = paramiko.SSHClient()
    known = Path.home() / ".ssh" / "known_hosts"
    if known.exists():
        client.load_host_keys(str(known))
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    started = time.monotonic()
    event = {"host_index": index, "auth_timeout_seconds": 60}
    try:
        client.connect(hosts[index], username=user, password=password, look_for_keys=False,
                       allow_agent=False, timeout=10, banner_timeout=10, auth_timeout=60)
        event["status"] = "AUTHENTICATED"
    except Exception as exc:
        event["status"] = "FAILED"
        event["error_type"] = type(exc).__name__
        text = str(exc).lower()
        event["reason"] = "TIMEOUT" if "timeout" in text or "timed out" in text else (
            "AUTH_REJECTED" if isinstance(exc, paramiko.AuthenticationException) else "OTHER")
        client.close()
        raise
    finally:
        event["elapsed_seconds"] = round(time.monotonic() - started, 3)
        with (Path.cwd() / "urma-bench" / "ssh-auth-events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event) + "\n")
        print(json.dumps({"ssh_auth": event}))
    return client
