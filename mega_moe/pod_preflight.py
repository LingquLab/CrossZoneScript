#!/usr/bin/env python3
"""从绿色端配置读取密码，经 SSH 采集两台 Pod 的只读预检并保留原始结果。"""
import concurrent.futures
import importlib.util
import json
import logging
from pathlib import Path
import re
import subprocess
import sys


def main(remote_name="remote_preflight.py", label="password-preflight"):
    logging.disable(logging.CRITICAL)
    root = Path.cwd() / "urma-bench"
    root.mkdir(exist_ok=True)
    deps = root / "ssh-deps"
    deps.mkdir(exist_ok=True)
    sys.path.insert(0, str(deps))
    if importlib.util.find_spec("paramiko") is None:
        command = [sys.executable, "-m", "pip", "--isolated", "install", "--disable-pip-version-check",
            "--no-input", "--no-cache-dir", "--target", str(deps), "--index-url", "https://pypi.org/simple",
            "--trusted-host", "pypi.org", "--trusted-host", "files.pythonhosted.org",
            "--timeout", "20", "--retries", "0", "paramiko"]
        installed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        (root / "ssh-deps-install.stdout.log").write_bytes(installed.stdout)
        (root / "ssh-deps-install.stderr.log").write_bytes(installed.stderr)
        if installed.returncode:
            print(json.dumps({"stage": "ssh_client_install", "exit": installed.returncode}))
            return 2
        print(json.dumps({"download": "paramiko", "trusted_hosts": ["pypi.org", "files.pythonhosted.org"]}))
    import paramiko
    info = Path(r"D:\project\moegaMoePod\环境信息\环境信息.md")
    raw = info.read_bytes()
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
        print("POD_CONFIG_VALIDATION_FAILED")
        return 2
    source = Path(__file__).with_name(remote_name).read_bytes()

    def collect(index):
        client = paramiko.SSHClient()
        known = Path.home() / ".ssh" / "known_hosts"
        if known.exists():
            client.load_host_keys(str(known))
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        row = {"host_index": index, "host": hosts[index], "collection_status": "FAIL"}
        try:
            client.connect(hosts[index], username=user, password=password, look_for_keys=False,
                           allow_agent=False, timeout=10, banner_timeout=10, auth_timeout=10)
            stdin, stdout, stderr = client.exec_command("timeout 105 python3 -", timeout=115)
            stdin.write(source)
            stdin.flush()
            stdin.channel.shutdown_write()
            output = stdout.read(131073)
            errors = stderr.read(8193)
            code = stdout.channel.recv_exit_status()
            (root / (label + "-host%d.stdout.json" % index)).write_bytes(output)
            (root / (label + "-host%d.stderr.log" % index)).write_bytes(errors)
            row["remote_exit"] = code
            if code != 0 or len(output) > 131072 or errors:
                row["stage"] = "remote_collection"
                row["stderr_bytes"] = len(errors)
            else:
                row["report"] = json.loads(output)
                row["collection_status"] = "PASS"
        except Exception as exc:
            row["error_type"] = type(exc).__name__
        finally:
            client.close()
        return row

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(pool.map(collect, [0, 1]))
    (root / (label + "-summary.json")).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))
    return 0 if all(row["collection_status"] == "PASS" for row in rows) else 3


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"stage": "preflight_wrapper", "error_type": type(exc).__name__}))
        raise SystemExit(4)
