#!/usr/bin/env python3
"""Safe OpenSSH transport for 94pod from the green-zone Windows bridge.

Reads approved host/credential metadata from D:\\project\\moegaMoePod\\环境信息,
prefers existing verified SSH keys, falls back to SSH_ASKPASS private pipe,
and never logs, prints, or returns credentials.
"""
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


DEFAULT_CRED_DIR = Path(r"D:\project\moegaMoePod\环境信息")
DEFAULT_CONTROLLER = "141.61.94.99"


class TransportError(Exception):
    pass


def find_credential_file(path_override=None):
    if path_override:
        p = Path(path_override)
        if p.is_file():
            return p
    default_file = DEFAULT_CRED_DIR / "环境信息.md"
    if default_file.is_file():
        return default_file
    if DEFAULT_CRED_DIR.is_dir():
        for ext in ("*.md", "*.txt"):
            matches = sorted(DEFAULT_CRED_DIR.glob(ext))
            if matches:
                return matches[0]
    raise TransportError("CREDENTIAL_FILE_NOT_FOUND")


def read_pod_credentials(target_host=DEFAULT_CONTROLLER, cred_file=None):
    path = find_credential_file(cred_file)
    raw = path.read_bytes()
    if len(raw) > 65536:
        raise TransportError("DOCUMENT_TOO_LARGE")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("gb18030")

    aliases = {
        "user": "user|username|用户名|用户|账号|帐号|账户|登录用户|ssh用户",
        "password": "password|passwd|pwd|密码|口令|登录密码",
        "port": "port|端口|ssh端口",
    }
    sections = []
    section = {"fields": {k: [] for k in aliases}, "hosts": set(), "host_passwords": {}}
    sections.append(section)
    for line in text.splitlines():
        line = re.sub(r"^\s*[-*]\s+", "", line.strip())
        if line.startswith("|"):
            cells = [v.strip() for v in line.strip("|").split("|")]
            if len(cells) == 2:
                line = cells[0] + ":" + cells[1]
        matched = False
        for key, names in aliases.items():
            m = re.fullmatch(
                r"\s*[*`]*(?:" + names + r")[*`]*(?:\s*[:：=]\s*|\s+)(.*?)\s*",
                line,
                re.I,
            )
            if m:
                val = m.group(1).strip()
                if len(val) >= 2 and val.startswith("`") and val.endswith("`"):
                    val = val[1:-1]
                section["fields"][key].append(val)
                matched = True
        if not matched:
            hosts = re.findall(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])", line)
            if not hosts and (
                "【" in line or re.search(r"pod|pc16|a5-1d", line, re.I)
            ):
                section = {"fields": {k: [] for k in aliases}, "hosts": set(), "host_passwords": {}}
                sections.append(section)
            section["hosts"].update(hosts)
            if len(hosts) == 1:
                inline = re.fullmatch(re.escape(hosts[0]) + r"\s+(\S+)", line)
                if inline:
                    section["host_passwords"].setdefault(hosts[0], []).append(inline.group(1))

    selected = [s for s in sections if target_host in s["hosts"]]
    if len(selected) != 1:
        raise TransportError("HOST_GROUP_MISSING_OR_AMBIGUOUS")
    sec = selected[0]
    hosts = [target_host] + sorted(sec["hosts"] - {target_host}, key=ipaddress.ip_address)
    fields = {k: list(dict.fromkeys(v)) for k, v in sec["fields"].items()}
    if not fields["user"]:
        raise TransportError("USER_FIELD_MISSING")
    user = fields["user"][0]
    ports = fields["port"] or ["22"]
    port = int(ports[0])
    passwords = {}
    default_pw = fields["password"][0] if fields["password"] else None
    for h in hosts:
        if h in sec["host_passwords"]:
            passwords[h] = sec["host_passwords"][h][0]
        elif default_pw is not None:
            passwords[h] = default_pw
    return {
        "cred_file": str(path),
        "hosts": hosts,
        "user": user,
        "port": port,
        "passwords": passwords,
    }


def find_ssh():
    if os.name != "nt":
        exe = shutil.which("ssh")
        if exe:
            return Path(exe)
    candidates = []
    for name in ("git", "bash", "ssh"):
        exe = shutil.which(name)
        if exe:
            path = Path(exe).resolve()
            if path.parent.name.lower() == "bin" and path.parent.parent.name.lower() == "usr":
                candidates.append(path.parent / "ssh.exe")
            for parent in list(path.parents)[:3]:
                candidates.append(parent / "usr" / "bin" / "ssh.exe")
    for base in (os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            candidates.extend([
                Path(base) / "Git/usr/bin/ssh.exe",
                Path(base) / "Programs/Git/usr/bin/ssh.exe",
            ])
    for cand in candidates:
        if cand.is_file() and cand.with_name("sh.exe").is_file():
            return cand
    raise TransportError("SHELL_CAPABLE_OPENSSH_NOT_FOUND")


def candidate_identities(user, host, port):
    keys = []
    reg = Path.home() / ".ssh/tilexr-pod94-86d5.json"
    if reg.is_file():
        try:
            rec = json.loads(reg.read_text(encoding="utf-8"))
            cand = Path(rec.get("identity_file", ""))
            if cand.is_file():
                keys.append(cand)
        except Exception:
            pass
    for name in ("id_ed25519", "id_rsa"):
        p = Path.home() / ".ssh" / name
        if p.is_file() and p not in keys:
            keys.append(p)
    return keys


class PodSSH:
    def __init__(self, target_host=DEFAULT_CONTROLLER, cred_file=None, work_dir=None):
        info = read_pod_credentials(target_host=target_host, cred_file=cred_file)
        self.cred_file = info["cred_file"]
        self.hosts = info["hosts"]
        self.user = info["user"]
        self.port = info["port"]
        self._has_password = {h: (h in info["passwords"]) for h in self.hosts}
        self.ssh = find_ssh()
        self.known = Path.home() / ".ssh/known_hosts"
        self.known.parent.mkdir(parents=True, exist_ok=True)
        self.work_dir = Path(work_dir) if work_dir else (Path.cwd() / "pod94-ssh-work")
        self.work_dir.mkdir(parents=True, exist_ok=True)

    def _base_opts(self):
        opts = [
            "-T",
            "-o", "StrictHostKeyChecking=accept-new",
            "-o", "UserKnownHostsFile=" + self.known.as_posix(),
            "-o", "ConnectTimeout=10",
            "-o", "ConnectionAttempts=1",
        ]
        return opts

    def run_python(self, node_idx, python_source, timeout=120, remote_args=None):
        host = self.hosts[node_idx]
        remote_cmd = "python3 -"
        if remote_args:
            import shlex
            remote_cmd = "python3 - " + " ".join(shlex.quote(str(a)) for a in remote_args)
        payload = python_source.encode("utf-8")

        # 1) Try SSH keys first (fast, BatchMode=yes)
        for key in candidate_identities(self.user, host, self.port):
            cmd = [
                str(self.ssh),
                *self._base_opts(),
                "-o", "BatchMode=yes",
                "-o", "PreferredAuthentications=publickey",
                "-o", "PubkeyAuthentication=yes",
                "-o", "PasswordAuthentication=no",
                "-o", "KbdInteractiveAuthentication=no",
                "-o", "IdentitiesOnly=yes",
                "-i", key.as_posix(),
                "-p", str(self.port),
                f"{self.user}@{host}",
                remote_cmd,
            ]
            try:
                res = subprocess.run(cmd, input=payload, capture_output=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                return {"ok": False, "node": node_idx, "host": host, "auth": f"key:{key.name}", "error": "SSH_TIMEOUT"}
            stderr_txt = res.stderr.decode("utf-8", errors="replace")
            if res.returncode == 255 and "permission denied" in stderr_txt.lower():
                continue
            return {
                "ok": res.returncode == 0,
                "returncode": res.returncode,
                "node": node_idx,
                "host": host,
                "auth": f"key:{key.name}",
                "stdout": res.stdout.decode("utf-8", errors="replace"),
                "stderr": stderr_txt[:2000],
            }

        # 2) Fallback to SSH_ASKPASS password auth if available
        if not self._has_password.get(host):
            return {"ok": False, "node": node_idx, "host": host, "auth": "none", "error": "AUTH_FAILED_NO_PASSWORD"}

        with tempfile.TemporaryDirectory(prefix="askpass-", dir=self.work_dir) as tmp:
            helper = Path(tmp) / "askpass.sh"
            helper.write_text(
                '#!/bin/sh\nexec "$POD94_PYTHON" "$POD94_ASKPASS_PY" --askpass "$@"\n',
                encoding="utf-8",
                newline="\n",
            )
            helper.chmod(0o700)
            env = dict(
                os.environ,
                SSH_ASKPASS=helper.as_posix(),
                SSH_ASKPASS_REQUIRE="force",
                DISPLAY="unused:0",
                POD94_PYTHON=Path(sys.executable).as_posix(),
                POD94_ASKPASS_PY=Path(__file__).resolve().as_posix(),
                POD94_CRED_FILE=self.cred_file,
                POD94_CONTROLLER=self.hosts[0],
                POD94_TARGET_HOST=host,
            )
            cmd = [
                str(self.ssh),
                *self._base_opts(),
                "-o", "BatchMode=no",
                "-o", "NumberOfPasswordPrompts=1",
                "-o", "PreferredAuthentications=password",
                "-o", "PubkeyAuthentication=no",
                "-p", str(self.port),
                f"{self.user}@{host}",
                remote_cmd,
            ]
            try:
                res = subprocess.run(cmd, input=payload, capture_output=True, env=env, timeout=timeout)
            except subprocess.TimeoutExpired:
                return {"ok": False, "node": node_idx, "host": host, "auth": "password", "error": "SSH_TIMEOUT"}
            return {
                "ok": res.returncode == 0,
                "returncode": res.returncode,
                "node": node_idx,
                "host": host,
                "auth": "password",
                "stdout": res.stdout.decode("utf-8", errors="replace"),
                "stderr": res.stderr.decode("utf-8", errors="replace")[:2000],
            }

    def run_cmd_bytes(self, node_idx, remote_cmd, stdin_bytes=b"", timeout=300):
        host = self.hosts[node_idx]
        for key in candidate_identities(self.user, host, self.port):
            cmd = [
                str(self.ssh),
                *self._base_opts(),
                "-o", "BatchMode=yes",
                "-o", "PreferredAuthentications=publickey",
                "-o", "PubkeyAuthentication=yes",
                "-o", "PasswordAuthentication=no",
                "-o", "KbdInteractiveAuthentication=no",
                "-o", "IdentitiesOnly=yes",
                "-i", key.as_posix(),
                "-p", str(self.port),
                f"{self.user}@{host}",
                remote_cmd,
            ]
            try:
                res = subprocess.run(cmd, input=stdin_bytes, capture_output=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                return {"ok": False, "node": node_idx, "host": host, "error": "SSH_TIMEOUT"}
            stderr_txt = res.stderr.decode("utf-8", errors="replace")
            if res.returncode == 255 and "permission denied" in stderr_txt.lower():
                continue
            return {
                "ok": res.returncode == 0,
                "returncode": res.returncode,
                "node": node_idx,
                "host": host,
                "auth": f"key:{key.name}",
                "stdout": res.stdout.decode("utf-8", errors="replace"),
                "stderr": stderr_txt[:2000],
            }
        return {"ok": False, "node": node_idx, "host": host, "error": "KEY_AUTH_FAILED"}


def _askpass_main():
    prompt = " ".join(sys.argv[2:]).lower()
    if "password" not in prompt and "密码" not in prompt:
        return 1
    info = read_pod_credentials(
        target_host=os.environ["POD94_CONTROLLER"],
        cred_file=os.environ.get("POD94_CRED_FILE"),
    )
    pw = info["passwords"].get(os.environ["POD94_TARGET_HOST"])
    if not pw:
        return 1
    sys.stdout.write(pw + "\n")
    return 0


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--askpass":
        raise SystemExit(_askpass_main())
